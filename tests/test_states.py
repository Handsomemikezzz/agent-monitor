#!/usr/bin/python3
"""State transition tests: feeds hook events and fake transcripts to bin/agent-status
in a throwaway state folder and checks what it decides.

    /usr/bin/python3 tests/test_states.py
"""
import json, os, shutil, subprocess, sys, tempfile, time
BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "agent-status")
D = tempfile.mkdtemp(prefix="agent-status-test-")
# A home of our own, so the apps' real files (Claude Desktop, Codex) stay out of it.
HOME = os.path.join(D, "home")
os.makedirs(HOME)
base = dict(os.environ, AGENT_STATUS_DIR=D, CLAUDE_CODE_ENTRYPOINT="cli", HOME=HOME)
for _k in ("CLAUDE_CODE_HOST_SESSION_ID", "T3CODE_THREAD_ID", "T3_ACP_MCP_NODE",
           "T3_ACP_MCP_ENDPOINT", "T3_ACP_MCP_AUTHORIZATION", "ORCA_AGENT_SESSION_ID",
           "ORCA_TERMINAL_HANDLE", "ORCA_PANE_KEY", "ORCA_WORKTREE_ID",
           "CODEX_HOME", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE", "__CFBundleIdentifier"):
    base.pop(_k, None)
os.makedirs(D, exist_ok=True)
def iso(): return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
class S:
    def __init__(s, sid, env, tool="claude", meta=None):
        s.sid, s.env, s.tool = sid, env, tool; s.tr = os.path.join(D, sid + ".jsonl")
        with open(s.tr, "w") as f:
            if meta is not None:  # a Codex rollout starts with its session_meta line
                f.write(json.dumps({"type": "session_meta", "payload": meta}) + "\n")
    def line(s, d): open(s.tr, "a").write(json.dumps(dict(d, timestamp=iso())) + "\n")
    def hook(s, ev, **kw):
        data = dict(hook_event_name=ev, session_id=s.sid, cwd="/tmp/p", transcript_path=s.tr)
        data.update(kw)
        subprocess.run([BIN, "hook", s.tool], input=json.dumps(data), text=True, env=s.env)
    def state(s):
        for r in json.loads(subprocess.run([BIN, "dump"], capture_output=True, text=True, env=base).stdout):
            if r["session_id"] == s.sid and not r.get("hidden"):
                return "%s/%s/%s" % (r["state"], r.get("reason") or "-", "seen" if r.get("seen") else "unseen")
        return "hidden"
    def check(s, label, want):
        got = s.state(); print("ok  " if got == want else "FAIL", label, got, "" if got == want else "(want %s)" % want)
        if got != want:
            FAILED.append(label)
FAILED = []
END = {"type": "assistant", "message": {"stop_reason": "end_turn", "content": []}}
a = S("cli-1", base)
a.hook("UserPromptSubmit", prompt="hi"); a.line({"type": "user", "message": {"content": "hi"}})
a.check("prompt sent", "running/-/seen")
a.line({"type": "assistant", "message": {"stop_reason": "tool_use", "content": []}}); time.sleep(.2)
a.hook("PermissionRequest", tool_name="Bash"); a.check("approval asked", "waiting/permission/seen")
time.sleep(3); a.line({"type": "user", "message": {"content": [{"type": "tool_result", "content": "[Request interrupted by user for tool use]"}]}})
a.check("denied, no hook", "idle/interrupted/seen")
a.hook("UserPromptSubmit", prompt="2"); time.sleep(3); a.line(END)
a.check("finished, Stop missed", "done/-/unseen")
subprocess.run([BIN, "open", "claude-cli-1"], env=dict(base, PATH="/nonexistent"), capture_output=True)
a.check("clicked in menu", "done/-/seen")
a.hook("UserPromptSubmit", prompt="3"); time.sleep(3); a.line({"type": "user", "message": {"content": "[Request interrupted by user]"}})
a.check("Esc, no hook", "idle/interrupted/seen")
a.hook("UserPromptSubmit", prompt="4"); a.hook("Stop"); a.check("Stop hook", "done/-/unseen")
a.hook("SessionEnd", reason="other"); a.check("CLI session closed", "hidden")
# A Desktop session: the app ends sessions when it quits and resumes them later.
d = S("desk-1", dict(base, CLAUDE_CODE_ENTRYPOINT="claude-desktop", CLAUDE_CODE_HOST_SESSION_ID="local_test-desk-1"))
d.hook("UserPromptSubmit", prompt="x"); d.line(END); d.hook("Stop")
d.check("desktop turn done", "done/-/unseen")
d.hook("SessionEnd", reason="other"); d.check("app quit keeps it", "done/-/unseen")
d.hook("SessionStart", source="resume"); d.check("app resumes it", "done/-/unseen")
# A session we never saw before, resumed after its turn already finished: an old
# chat reopened, not news.
n = S("new-1", base); n.line(END); time.sleep(1)
n.hook("SessionStart", source="resume"); n.check("old chat reopened", "done/-/seen")

# Claude Desktop's own unread marks decide for chats whose finish we didn't watch.
def desktop_session(cli_id, desk_id):
    p = os.path.join(HOME, "Library/Application Support/Claude/claude-code-sessions/a/b")
    os.makedirs(p, exist_ok=True)
    now_ms = int(time.time() * 1000)
    json.dump({"sessionId": desk_id, "cliSessionId": cli_id, "cwd": "/tmp/p", "title": cli_id,
               "lastActivityAt": now_ms, "lastFocusedAt": now_ms - 3600 * 1000, "isArchived": False},
              open(os.path.join(p, desk_id + ".json"), "w"))
def desktop_unread(ids):
    """Writes Desktop's Local Storage the way Chromium does: one LevelDB log record."""
    def varint(n):
        out = b""
        while n >= 0x80: out += bytes([n & 0x7F | 0x80]); n >>= 7
        return out + bytes([n])
    key = b"_https://claude.ai\x00\x01epitaxy-unread-v1"
    val = b"\x01" + json.dumps({"state": {"unreadIds": ids, "explicitUnreadIds": [], "stoppedRuns": []},
                                "version": 0}).encode()
    batch = (1).to_bytes(8, "little") + (1).to_bytes(4, "little") + b"\x01" + varint(len(key)) + key + varint(len(val)) + val
    p = os.path.join(HOME, "Library/Application Support/Claude/Local Storage/leveldb")
    os.makedirs(p, exist_ok=True)
    open(os.path.join(p, "000003.log"), "wb").write(b"\0\0\0\0" + len(batch).to_bytes(2, "little") + b"\x01" + batch)
desktop_unread(["local_dd-unread"])
desk = dict(base, CLAUDE_CODE_ENTRYPOINT="claude-desktop")
for sid, want in (("dd-unread", "done/-/unseen"), ("dd-read", "done/-/seen")):
    desktop_session(sid, "local_" + sid)
    s = S(sid, dict(desk, CLAUDE_CODE_HOST_SESSION_ID="local_" + sid)); s.line(END); time.sleep(1)
    s.hook("SessionStart", source="resume")
    s.check("old Desktop chat, Desktop says %s" % want.split("/")[-1], want)

# A terminal session whose process is gone has ended, even with no end hook.
REG = os.path.join(HOME, ".claude/sessions")
os.makedirs(REG)
proc = subprocess.Popen(["/bin/sleep", "60"])
json.dump({"pid": proc.pid, "sessionId": "cli-dead-1"}, open(os.path.join(REG, "%d.json" % proc.pid), "w"))
k = S("cli-dead-1", base)
k.hook("UserPromptSubmit", prompt="x"); k.hook("Stop"); k.check("terminal session alive", "done/-/unseen")
proc.kill(); proc.wait(); os.remove(os.path.join(REG, "%d.json" % proc.pid))
k.check("terminal closed, no end hook", "hidden")

# Claude Code's own registry decides running / waiting / turn over, no hooks needed.
rproc = subprocess.Popen(["/bin/sleep", "60"])
def registry(sid, status, waiting_for=None):
    json.dump({"pid": rproc.pid, "sessionId": sid, "cwd": "/tmp/p", "kind": "interactive", "status": status,
               "waitingFor": waiting_for, "statusUpdatedAt": int(time.time() * 1000)},
              open(os.path.join(REG, "%d.json" % rproc.pid), "w"))
r = S("reg-1", base)
os.makedirs(os.path.join(HOME, ".claude/projects/p"), exist_ok=True)
os.symlink(r.tr, os.path.join(HOME, ".claude/projects/p/reg-1.jsonl"))
registry("reg-1", "busy"); r.check("registry: busy, no hooks", "running/-/seen")
time.sleep(1); registry("reg-1", "waiting", "input needed"); r.check("registry: asks a question", "waiting/question/seen")
time.sleep(1); registry("reg-1", "waiting", "permission prompt"); r.check("registry: approval", "waiting/permission/seen")
time.sleep(1); registry("reg-1", "busy"); r.check("registry: answered", "running/-/seen")
time.sleep(1); r.line(END); registry("reg-1", "idle"); r.check("registry: turn finished", "done/-/unseen")
time.sleep(1); registry("reg-1", "busy"); r.check("registry: next turn", "running/-/seen")
time.sleep(1); r.line({"type": "user", "message": {"content": "[Request interrupted by user]"}}); registry("reg-1", "idle")
r.check("registry: Esc", "idle/interrupted/seen")
time.sleep(1); registry("reg-1", "busy")
r.line({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "ExitPlanMode", "input": {}}]}})
time.sleep(1); registry("reg-1", "waiting", "permission prompt"); r.check("registry: plan review", "waiting/plan/seen")
rproc.kill(); rproc.wait(); os.remove(os.path.join(REG, "%d.json" % rproc.pid))

# Running sessions keep their place in the panel while they work.
def order():
    out = json.loads(subprocess.run([BIN, "status"], capture_output=True, text=True, env=base).stdout)
    return [x["key"] for x in out["sessions"] if x["key"] in ("claude-ord-1", "claude-ord-2")]
o1 = S("ord-1", base); o1.hook("UserPromptSubmit", prompt="a"); time.sleep(1.1)
o2 = S("ord-2", base); o2.hook("UserPromptSubmit", prompt="b"); time.sleep(1.1)
before = order(); time.sleep(2.5)
o1.line({"type": "assistant", "message": {"stop_reason": "tool_use", "content": []}}); o1.hook("PostToolUse", tool_name="Bash")
after = order()
ok = before == after == ["claude-ord-2", "claude-ord-1"]
print("ok  " if ok else "FAIL", "running sessions keep their order", after)
if not ok: FAILED.append("order")
# No timers: a long-running turn stays running, and an unread finish stays unread.
def age(sess, hours):
    p = os.path.join(D, "claude-%s.json" % sess.sid)
    r = json.load(open(p)); r["updated_at"] -= hours * 3600; json.dump(r, open(p, "w"))
lr = S("long-run-1", base)
lr.hook("UserPromptSubmit", prompt="build"); age(lr, 2)
lr.check("running for 2 hours, no events", "running/-/seen")
lu = S("long-unread-1", base)
lu.hook("UserPromptSubmit", prompt="x"); lu.hook("Stop"); age(lu, 30)
lu.check("finished 30 hours ago, never looked at", "done/-/unseen")
# A Desktop app quitting mid-turn ends that turn, but keeps the session.
q = S("desk-quit-1", dict(base, CLAUDE_CODE_ENTRYPOINT="claude-desktop", CLAUDE_CODE_HOST_SESSION_ID="local_test-desk-quit"))
q.hook("UserPromptSubmit", prompt="x"); q.hook("SessionEnd", reason="other")
q.check("app quit while running", "idle/-/seen")

# Codex: the app's own internal sessions (no transcript) and subagent threads stay out.
TASK_DONE = {"type": "event_msg", "payload": {"type": "task_complete"}}
c = S("codex-user-1", base, tool="codex", meta={"thread_source": "user", "source": "vscode"})
c.hook("UserPromptSubmit", prompt="x"); c.line(TASK_DONE); c.hook("Stop")
c.check("codex thread you started", "done/-/unseen")
i = S("codex-internal-1", base, tool="codex")
i.hook("UserPromptSubmit", prompt="# Overview", transcript_path=None); i.hook("Stop", transcript_path=None)
i.check("codex app internal session", "hidden")
g = S("codex-sub-1", base, tool="codex", meta={"thread_source": "subagent", "source": {"subagent": {"thread_spawn": {}}}})
g.hook("UserPromptSubmit", prompt="explore"); g.line(TASK_DONE); g.hook("Stop")
g.check("codex subagent thread", "hidden")
# A Codex terminal session lives as long as the codex process that runs its hooks.
FAKE = os.path.join(D, "codex-fake")
os.symlink("/bin/sh", FAKE)
t = S("codex-term-1", base, tool="codex", meta={"thread_source": "user", "source": "cli"})
t.line(TASK_DONE)
for ev in ("UserPromptSubmit", "Stop"):
    open(os.path.join(D, ev), "w").write(json.dumps(dict(hook_event_name=ev, session_id=t.sid, cwd="/tmp/p",
                                                         transcript_path=t.tr, prompt="x")))
run = "'%s' hook codex < '%s'/UserPromptSubmit; '%s' hook codex < '%s'/Stop; sleep 60" % (BIN, D, BIN, D)
codex = subprocess.Popen([FAKE, "-c", run], env=base)
for _ in range(50):
    if t.state() == "done/-/unseen": break
    time.sleep(.2)
t.check("codex in a terminal", "done/-/unseen")
codex.kill(); codex.wait()
t.check("codex terminal closed, no end hook", "hidden")

# Antigravity: camelCase payloads, the event name on the command line, no prompt event.
class Agy(S):
    def __init__(s, sid):
        S.__init__(s, sid, base, tool="antigravity")
    def hook(s, ev, **kw):
        data = dict(conversationId=s.sid, workspacePaths=["/tmp/p"], transcriptPath=s.tr)
        data.update(kw)
        out = subprocess.run([BIN, "hook", "antigravity", ev], input=json.dumps(data), text=True,
                             env=s.env, capture_output=True).stdout
        return json.loads(out) if out.strip() else None
    def step(s, **d):
        s.line(dict(d, created_at=iso()))
a = Agy("agy-1")
out = a.hook("PreInvocation", invocationNum=0, lastUserInput="refactor the parser")
a.check("model invoked", "running/-/seen")
if out != {}: FAILED.append("PreInvocation output"); print("FAIL PreInvocation output", out)
out = a.hook("PreToolUse", toolCall={"name": "ask_question", "args": {}})
a.check("asks you a question", "waiting/question/seen")
if out != {"decision": "allow"}: FAILED.append("PreToolUse output"); print("FAIL PreToolUse output", out)
a.hook("PostToolUse", toolCall={"name": "ask_question", "args": {}})
a.check("question answered", "running/-/seen")
out = a.hook("Stop", terminationReason="model_stop", fullyIdle=True)
a.check("turn finished", "done/-/unseen")
if out != {"decision": "allow"}: FAILED.append("Stop output"); print("FAIL Stop output", out)
time.sleep(3)
a.step(type="USER_INPUT", status="DONE"); a.step(type="RUN_COMMAND", status="WAITING")
a.check("transcript: a step waits for approval", "waiting/permission/seen")
time.sleep(3)
a.step(type="PLANNER_RESPONSE", status="DONE", content="done")
a.check("transcript: reply with no tool calls", "done/-/unseen")

# 1. Hook waiting stays waiting even if transcript flushes assistant tool_use >2s later.
w = S("wait-keep-1", base)
w.hook("UserPromptSubmit", prompt="run"); w.hook("PermissionRequest", tool_name="Bash")
time.sleep(3); w.line({"type": "assistant", "message": {"stop_reason": "tool_use", "content": []}})
w.check("waiting stays waiting over assistant tool_use", "waiting/permission/seen")

# 2. Antigravity IDE gets its own bundle/jump, accepts WAITING within 2s, and skips T3 ACP.
ide_env = dict(base, __CFBundleIdentifier="com.google.antigravity-ide")
ide = S("agy-ide-1", ide_env, tool="antigravity")
subprocess.run([BIN, "hook", "antigravity", "PreInvocation"],
               input=json.dumps(dict(conversationId=ide.sid, workspacePaths=["/tmp/p"], transcriptPath=ide.tr,
                                     invocationNum=0, lastUserInput="fix")),
               text=True, env=ide_env, capture_output=True)
ide.line(dict(type="RUN_COMMAND", status="WAITING", created_at=iso()))
ide.check("antigravity WAITING within 2s", "waiting/permission/seen")
ide_st = json.loads(subprocess.run([BIN, "status"], capture_output=True, text=True, env=base).stdout)
ide_row = [x for x in ide_st["sessions"] if x["key"] == "antigravity-agy-ide-1"][0]
ide_rec = [r for r in json.loads(subprocess.run([BIN, "dump"], capture_output=True, text=True, env=base).stdout)
           if r["session_id"] == ide.sid][0]
ok = ide_row["bundle"] == "com.google.antigravity-ide" and ide_rec["jump"]["target"] == "com.google.antigravity-ide"
print("ok  " if ok else "FAIL", "antigravity IDE jump & bundle", ide_row["bundle"], ide_rec["jump"])
if not ok: FAILED.append("antigravity-ide-jump")

acp_tr = os.path.join(HOME, ".t3/userdata/providers/antigravity/x/antigravity-acp/brain/acp-1/transcript_full.jsonl")
os.makedirs(os.path.dirname(acp_tr), exist_ok=True)
subprocess.run([BIN, "hook", "antigravity", "PreInvocation"],
               input=json.dumps(dict(conversationId="acp-1", workspacePaths=["/tmp/p"], transcriptPath=acp_tr,
                                     invocationNum=0, lastUserInput="hi")),
               text=True, env=base, capture_output=True)
acp_found = any(r["session_id"] == "acp-1" for r in json.loads(subprocess.run([BIN, "dump"], capture_output=True, text=True, env=base).stdout))
print("ok  " if not acp_found else "FAIL", "antigravity ignores T3 ACP", acp_found)
if acp_found: FAILED.append("antigravity-acp-skip")

# 3. T3 Code threads from statev2.sqlite: running, waiting, unread, read, subagent, deep link.
import sqlite3
t3_dir = os.path.join(HOME, ".t3/userdata")
os.makedirs(t3_dir, exist_ok=True)
open(os.path.join(t3_dir, "environment-id"), "w").write("env-test-1\n")
t3_con = sqlite3.connect(os.path.join(t3_dir, "statev2.sqlite"))
t3_con.executescript("""
CREATE TABLE projection_projects (project_id TEXT PRIMARY KEY, title TEXT, workspace_root TEXT);
CREATE TABLE orchestration_v2_projection_threads (
  thread_id TEXT PRIMARY KEY, project_id TEXT, title TEXT, default_provider TEXT,
  runtime_mode TEXT, interaction_mode TEXT, active_provider_thread_id TEXT,
  created_at TEXT, updated_at TEXT, archived_at TEXT, deleted_at TEXT, payload_json TEXT, provider_instance_id TEXT);
CREATE TABLE orchestration_v2_projection_runs (
  run_id TEXT PRIMARY KEY, thread_id TEXT, ordinal INTEGER, provider TEXT,
  provider_thread_id TEXT, status TEXT, requested_at TEXT, completed_at TEXT, payload_json TEXT, provider_instance_id TEXT);
CREATE TABLE orchestration_v2_projection_runtime_requests (
  runtime_request_id TEXT PRIMARY KEY, thread_id TEXT, node_id TEXT, provider_turn_id TEXT,
  kind TEXT, status TEXT, created_at TEXT, resolved_at TEXT, payload_json TEXT);
CREATE TABLE orchestration_v2_projection_messages (
  message_id TEXT PRIMARY KEY, thread_id TEXT, run_id TEXT, node_id TEXT,
  role TEXT, is_streaming INTEGER, created_at TEXT, updated_at TEXT, payload_json TEXT);
""")
t_now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
t_old = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - 60))
t3_con.execute("INSERT INTO projection_projects VALUES ('p1', 'proj', '/tmp/proj')")
t3_con.execute("INSERT INTO orchestration_v2_projection_threads VALUES ('t-run', 'p1', 'Running Task', 'antigravity', 'full-access', 'default', '', ?, ?, NULL, NULL, ?, 'antigravity')",
               (t_old, t_now, json.dumps({"lastVisitedAt": t_old})))
t3_con.execute("INSERT INTO orchestration_v2_projection_runs VALUES ('r1', 't-run', 1, 'antigravity', '', 'running', ?, NULL, '{}', 'antigravity')", (t_now,))
t3_con.execute("INSERT INTO orchestration_v2_projection_messages VALUES ('m1', 't-run', 'r1', 'n1', 'user', 0, ?, ?, ?)", (t_now, t_now, json.dumps({"text": "fix bug"})))

t3_con.execute("INSERT INTO orchestration_v2_projection_threads VALUES ('t-wait', 'p1', 'Question Task', 'codex', 'full-access', 'default', '', ?, ?, NULL, NULL, ?, 'codex')",
               (t_old, t_now, json.dumps({"lastVisitedAt": t_old})))
t3_con.execute("INSERT INTO orchestration_v2_projection_runs VALUES ('r2', 't-wait', 1, 'codex', '', 'running', ?, NULL, '{}', 'codex')", (t_now,))
t3_con.execute("INSERT INTO orchestration_v2_projection_runtime_requests VALUES ('req1', 't-wait', 'n2', 'pt1', 'user_input', 'pending', ?, NULL, '{}')", (t_now,))

t3_con.execute("INSERT INTO orchestration_v2_projection_threads VALUES ('t-done', 'p1', 'Done Task', 'claudeAgent', 'full-access', 'default', '', ?, ?, NULL, NULL, ?, 'claudeAgent')",
               (t_old, t_now, json.dumps({"lastVisitedAt": t_old})))
t3_con.execute("INSERT INTO orchestration_v2_projection_runs VALUES ('r3', 't-done', 1, 'claudeAgent', '', 'completed', ?, ?, '{}', 'claudeAgent')", (t_old, t_now))

t3_con.execute("INSERT INTO orchestration_v2_projection_threads VALUES ('t-sub', 'p1', 'Subagent', 'antigravity', 'full-access', 'default', '', ?, ?, NULL, NULL, ?, 'antigravity')",
               (t_old, t_now, json.dumps({"lineage": {"relationshipToParent": "subagent"}})))
t3_con.execute("INSERT INTO orchestration_v2_projection_runs VALUES ('r4', 't-sub', 1, 'antigravity', '', 'running', ?, NULL, '{}', 'antigravity')", (t_now,))
t3_con.commit()

dump = {r["session_id"]: r for r in json.loads(subprocess.run([BIN, "dump"], capture_output=True, text=True, env=base).stdout)}
for sid, want in [("t-run", ("running", True)), ("t-wait", ("waiting", True)), ("t-done", ("done", False))]:
    r = dump.get(sid)
    ok = r is not None and r["state"] == want[0] and r["seen"] == want[1] and r["jump"]["target"] == "t3code://threads/env-test-1/" + sid
    print("ok  " if ok else "FAIL", "t3code " + sid, r and (r["state"], r["seen"], r["jump"]))
    if not ok: FAILED.append("t3-" + sid)
if "t-sub" in dump and not dump["t-sub"].get("hidden"):
    print("FAIL t3code subagent visible"); FAILED.append("t3-sub")
else:
    print("ok   t3code subagent hidden")

# Visiting t-done in T3 Code clears unread.
t_visit = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + 5))
t3_con.execute("UPDATE orchestration_v2_projection_threads SET payload_json = ? WHERE thread_id = 't-done'", (json.dumps({"lastVisitedAt": t_visit}),))
t3_con.commit(); t3_con.close()
dump2 = {r["session_id"]: r for r in json.loads(subprocess.run([BIN, "dump"], capture_output=True, text=True, env=base).stdout)}
ok = dump2["t-done"]["seen"] is True
print("ok  " if ok else "FAIL", "t3code visited clears unread", dump2["t-done"]["seen"])
if not ok: FAILED.append("t3-visit")

# The Codex app's own unread marks (its sidebar dots) decide, "Mark as unread" included.
import sqlite3
CX = os.path.join(HOME, ".codex"); os.makedirs(CX, exist_ok=True)
cx = sqlite3.connect(os.path.join(CX, "state_5.sqlite"))
cx.execute("CREATE TABLE threads (id TEXT, rollout_path TEXT, cwd TEXT, name TEXT, title TEXT, archived INTEGER,"
           " originator TEXT, thread_source TEXT, updated_at_ms INTEGER)")
cx.execute("CREATE TABLE thread_read_receipts (thread_id TEXT, first_unread_turn TEXT)")
gs = sqlite3.connect(os.path.join(CX, ".codex-global-state.sqlite"))
gs.execute("CREATE TABLE settings (scope TEXT, key TEXT, value TEXT)")
def codex_marks(ids):
    gs.execute("DELETE FROM settings")
    gs.execute("INSERT INTO settings VALUES ('global', 'electron-thread-read-state-v1', ?)",
               (json.dumps({"version": 1, "unreadByIdentity": {"me": {"local:abc": ids, "durable:x": ["cx-remote"]}}}),))
    gs.commit()
def codex_thread(sess, days_old):
    cx.execute("INSERT INTO threads VALUES (?, ?, '/tmp/p', ?, '', 0, 'Codex Desktop', 'user', ?)",
               (sess.sid, sess.tr, sess.sid, int((time.time() - days_old * 86400) * 1000)))
    cx.commit()
def codex_state(sid):
    for r in json.loads(subprocess.run([BIN, "dump"], capture_output=True, text=True, env=base).stdout):
        if r["session_id"] == sid:
            return "hidden" if r.get("hidden") else "%s/%s" % (r["state"], "seen" if r.get("seen") else "unseen")
    return "gone"
def expect(label, got, want):
    print("ok  " if got == want else "FAIL", label, got, "" if got == want else "(want %s)" % want)
    if got != want: FAILED.append(label)
appenv = dict(base, CODEX_INTERNAL_ORIGINATOR_OVERRIDE="Codex Desktop")
codex_marks([])
old = S("cx-old-1", appenv, tool="codex", meta={"thread_source": "user", "source": "vscode"}); old.line(TASK_DONE)
codex_thread(old, 3)
expect("old Codex chat, not marked", codex_state(old.sid), "gone")
codex_marks([old.sid])
expect("old Codex chat marked unread in the app", codex_state(old.sid), "done/unseen")
subprocess.run([BIN, "seen-all"], env=base)
expect("Mark read here sticks while the app's mark stays", codex_state(old.sid), "done/seen")
codex_marks([]); codex_state(old.sid); codex_marks([old.sid])
expect("marked unread again in the app", codex_state(old.sid), "done/unseen")
live = S("cx-live-1", appenv, tool="codex", meta={"thread_source": "user", "source": "vscode"})
codex_thread(live, 0); live.hook("UserPromptSubmit", prompt="x")
expect("Codex app thread running", codex_state(live.sid), "running/seen")
cx.execute("DELETE FROM threads WHERE id = ?", (live.sid,)); cx.commit(); os.remove(live.tr)
expect("thread deleted in the app", codex_state(live.sid), "gone")
cx.close(); gs.close()

# Orca's local session snapshot, desktop unread verdicts and provider identities.
import contextlib
import importlib.machinery
import importlib.util
import io
import socketserver
import threading
from unittest.mock import patch

sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("agent_status", BIN)
spec = importlib.util.spec_from_loader(loader.name, loader)
status = importlib.util.module_from_spec(spec)
loader.exec_module(status)

orca_dir = os.path.join(D, "orca")
orca_app = os.path.join(D, "Orca.app")
os.mkdir(orca_dir, 0o700)
orca_endpoint = os.path.join(orca_dir, "rpc.sock")
with open(os.path.join(orca_dir, "orca-runtime.json"), "w") as f:
    json.dump({"authToken": "fixture", "transports": [{"kind": "unix", "endpoint": orca_endpoint}]}, f)

orca_now = int(time.time() * 1000) + 5000
orca_rows = [
    {"orcaSessionId": "run", "state": "working", "stateStartedAt": orca_now,
     "paneKey": "structured-agent-session-run:leaf", "conversationName": "Orca chat", "prompt": "first"},
    {"orcaSessionId": "blocked", "state": "blocked", "paneKey": "terminal:blocked"},
    {"orcaSessionId": None, "state": "waiting", "paneKey": "terminal:waiting"},
    {"orcaSessionId": "unread", "state": "done", "stateStartedAt": orca_now,
     "activity": {"listed": True, "unread": True}},
    {"orcaSessionId": "on-screen", "state": "done", "stateStartedAt": orca_now,
     "activity": {"listed": True, "unread": False}},
    {"orcaSessionId": "interrupted", "state": "done", "interrupted": True, "stateStartedAt": orca_now,
     "activity": {"listed": True, "unread": True}},
]
for row in orca_rows:
    row["updatedAt"] = orca_now

orca_methods = []
orca_rpc_mode = {"mode": "ok"}
class OrcaRuntime(socketserver.StreamRequestHandler):
    def handle(self):
        req = json.loads(self.rfile.readline())
        method, params = req["method"], req["params"]
        orca_methods.append((method, params))
        if orca_rpc_mode["mode"] == "drop":
            return
        if orca_rpc_mode["mode"] == "error":
            self.wfile.write((json.dumps({"id": req["id"], "ok": False, "error": {"code": "busy"}}) + "\n").encode())
            return
        result = {
            "worktree.ps": {"worktrees": [
                {"worktreeId": "folder:test", "hostId": "local", "displayName": "Test", "agents": orca_rows}
            ]},
            "session.tabs.list": {"tabs": [{"id": "agent-session:run", "type": "agent-session"}]},
            "terminal.resolvePane": {"terminal": {"handle": "term_fixture"}},
        }.get(method, {})
        response = dict(id=req["id"], ok=req["authToken"] == "fixture", result=result)
        self.wfile.write((json.dumps(response) + "\n").encode())

managed_env = dict(base, ORCA_AGENT_SESSION_ID="orca_session_id:run")
for tool, event in (("claude", "UserPromptSubmit"), ("codex", "UserPromptSubmit"), ("antigravity", "Stop")):
    if tool == "antigravity":
        sess = Agy("orca-hook-" + tool)
        sess.env = dict(base, ORCA_TERMINAL_HANDLE="term_fixture")
    else:
        sess = S("orca-hook-" + tool, managed_env, tool)
    output = sess.hook(event)
    expect("Orca hook ignored by " + tool, sess.state(), "hidden")
    if tool == "antigravity":
        expect("Orca Antigravity hook still responds", output, {"decision": "allow"})

# Rework #8: __CFBundleIdentifier == com.stablyai.orca also identifies Orca hooks.
orca_bundle_codex = S("orca-bundle-codex", dict(base, __CFBundleIdentifier="com.stablyai.orca"), "codex")
orca_bundle_codex.hook("UserPromptSubmit")
expect("Orca __CFBundleIdentifier hook ignored by codex", orca_bundle_codex.state(), "hidden")

# Existing hook records, and Claude's live registry, also must not revive a duplicate.
claude_managed = S("orca-registry", base)
claude_managed.hook("UserPromptSubmit")
registry = os.path.join(HOME, ".claude", "sessions", "orca.json")
with open(registry, "w") as f:
    json.dump({"pid": os.getpid(), "sessionId": claude_managed.sid, "entrypoint": "orca",
               "kind": "sdk", "status": "busy", "statusUpdatedAt": orca_now}, f)
codex_managed = S("orca-native-codex", base, "codex", {"thread_source": "user"})
codex_managed.line({"type": "event_msg", "payload": {"type": "task_started"}})
codex_resumed = S("orca-resumed-codex", base, "codex", {"thread_source": "user"})
codex_resumed.line({"type": "event_msg", "payload": {"type": "task_started"}})
codex_fork_parent = S("orca-fork-parent-codex", base, "codex", {"thread_source": "user"})
codex_fork_parent.line({"type": "event_msg", "payload": {"type": "task_started"}})
codex_returned = S("orca-returned-codex", base, "codex", {"thread_source": "user"})
codex_returned.line({"type": "event_msg", "payload": {"type": "task_started"}})
with contextlib.closing(sqlite3.connect(os.path.join(CX, "state_5.sqlite"))) as db:
    for s, title in (
        (codex_managed, "Orca chat"),
        (codex_resumed, "Resumed chat"),
        (codex_fork_parent, "Fork parent"),
        (codex_returned, "Returned to Codex"),
    ):
        db.execute("INSERT INTO threads VALUES (?, ?, '/tmp/p', '', ?, 0, 'Codex Desktop', 'user', ?)",
                   (s.sid, s.tr, title, orca_now))
    db.commit()
agy_managed = Agy("orca-native-agy")
agy_managed.hook("PreInvocation")
agy_managed.step(type="RUN_COMMAND", status="WAITING")
claude_resumed = S("orca-resumed-claude", base)
with open(os.path.join(HOME, ".claude", "sessions", "resumed.json"), "w") as f:
    json.dump({"pid": os.getpid(), "sessionId": claude_resumed.sid, "entrypoint": "cli",
               "kind": "interactive", "status": "busy", "statusUpdatedAt": orca_now}, f)
os.mkdir(os.path.join(orca_dir, "agent-hooks"))
orca_domain = sqlite3.connect(os.path.join(orca_dir, "agent-session-domain.db"))
orca_hooks = sqlite3.connect(os.path.join(orca_dir, "agent-hooks", "last-status.db"))
for db in (orca_domain, orca_hooks):
    db.execute("PRAGMA journal_mode = WAL")
orca_domain.execute("CREATE TABLE agent_session_records (record_json TEXT)")
for rec_json in (
    # Created by Orca: stays deduplicated even after Orca quits (rework #5).
    {"sessionId": "chat-created-codex", "provider": "codex", "updatedAt": orca_now,
     "providerHandleChain": [{"origin": "created", "handle": {"threadId": codex_managed.sid}}]},
    # Resumed in Orca previously, not currently listed: must NOT be deduplicated (rework #6).
    {"sessionId": "chat-resumed-codex", "provider": "codex", "updatedAt": orca_now,
     "providerHandleChain": [{"origin": "resumed", "handle": {"threadId": codex_resumed.sid}}]},
    # Forked in Orca: older parent handle must NOT be deduplicated (rework #6).
    {"sessionId": "chat-forked-codex", "provider": "codex", "updatedAt": orca_now,
     "providerHandleChain": [{"origin": "resumed", "handle": {"threadId": codex_fork_parent.sid}},
                             {"origin": "forked", "handle": {"threadId": "orca-fork-child"}}]},
    # Created in Orca, later resumed in Codex App with a newer standalone hook (rework #6).
    {"sessionId": "chat-returned-codex", "provider": "codex", "updatedAt": orca_now - 60000,
     "providerHandleChain": [{"origin": "created", "handle": {"threadId": codex_returned.sid}}]},
    # Created in Orca, later resumed standalone in iTerm (rework #6).
    {"sessionId": "chat-resumed-claude", "provider": "claude", "updatedAt": orca_now,
     "providerHandleChain": [{"origin": "created", "handle": {"sessionId": claude_resumed.sid}}]},
):
    orca_domain.execute("INSERT INTO agent_session_records VALUES (?)", (json.dumps(rec_json),))
orca_hooks.execute("CREATE TABLE rows (key TEXT, value TEXT)")
orca_hooks.execute("INSERT INTO rows VALUES (?, ?)", ("entry\x00terminal:blocked", json.dumps({
    "payload": {"agentType": "antigravity"}, "providerSession": {"id": agy_managed.sid}
})))
for db in (orca_domain, orca_hooks):
    db.commit()
# Simulate user returning to Codex App after Orca's older updatedAt.
codex_returned.hook("UserPromptSubmit", prompt="back in codex")

# Rework #9: _sqlite_rows with literal=True handles glob metacharacters in paths.
glob_db = os.path.join(orca_dir, "literal[1].sqlite")
with contextlib.closing(sqlite3.connect(glob_db)) as db:
    db.execute("CREATE TABLE kv (k TEXT)")
    db.execute("INSERT INTO kv VALUES ('ok')")
    db.commit()
expect("sqlite_rows literal path with glob chars",
       status._sqlite_rows(glob_db, "SELECT k FROM kv", (), literal=True), [("ok",)])

def current_status():
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        status.cmd_status()
    return json.loads(out.getvalue())["sessions"]

with patch.dict(os.environ, base, clear=True), patch.multiple(status, STATE_DIR=D, CODEX_HOME="~/.codex",
                                                                ORCA_APP=orca_app, ORCA_DATA=orca_dir), \
     patch.object(status, "_app_of", return_value="com.googlecode.iterm2"):
    status.AGENTS["claude"]._apps.clear()
    with socketserver.UnixStreamServer(orca_endpoint, OrcaRuntime) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            expect("Orca uninstalled skips runtime", any(r["tool"] == "orca" for r in current_status()), False)
            expect("Orca uninstalled sends no RPC", orca_methods, [])
            os.mkdir(orca_app)
            sessions = current_status()
            keys = {r["key"] for r in sessions}
            expect("Orca has its own group and bundle",
                   {(r["app"], r["bundle"]) for r in sessions if r["tool"] == "orca"},
                   {("Orca", "com.stablyai.orca")})
            # Rework #7: interrupted row is hidden, so only 4 active Orca rows appear.
            expect("Orca maps chat, terminal and interrupted states",
                   sorted(r["kind"] for r in sessions if r["tool"] == "orca"),
                   ["running", "unread", "waiting", "waiting"])
            expect("Orca interrupted session is hidden", "orca-interrupted" in keys, False)
            expect("Orca registry, Codex chat and Antigravity transcript are deduplicated",
                   keys & {"claude-" + claude_managed.sid,
                           "codex-" + codex_managed.sid,
                           "antigravity-" + agy_managed.sid}, set())
            # Rework #6: resumed, fork-parent, returned Codex and standalone iTerm Claude remain visible.
            expect("Orca dedup preserves resumed/forked/standalone sessions",
                   {"codex-" + codex_resumed.sid,
                    "codex-" + codex_fork_parent.sid,
                    "codex-" + codex_returned.sid,
                    "claude-" + claude_resumed.sid} <= keys, True)

            # Rework #1 (Python): display-only/updatedAt churn does not rewrite record or touch .changed.
            changed_marker = os.path.join(D, ".changed")
            marker_before = os.stat(changed_marker).st_mtime_ns if os.path.exists(changed_marker) else None
            saved_keys = []
            orig_save = status.save
            def spy_save(k, rec, notify=False):
                saved_keys.append((k, notify))
                return orig_save(k, rec, notify=notify)
            orca_rows[0].update(updatedAt=orca_now + 2000, conversationName="Renamed chat", prompt="second")
            with patch.object(status, "save", side_effect=spy_save):
                sessions = current_status()
            run_out = next(r for r in sessions if r["key"] == "orca-run")
            expect("Orca display churn does not rewrite record", any(k == "orca-run" for k, _ in saved_keys), False)
            expect("Orca display churn still returns fresh title/prompt and keeps since",
                   (run_out["name"], run_out["prompt"], run_out["updated_at"]),
                   ("Renamed chat", "second", orca_now / 1000))
            marker_after = os.stat(changed_marker).st_mtime_ns if os.path.exists(changed_marker) else None
            expect("Orca scan never touches .changed", marker_after, marker_before)

            # Rework #3: transient RPC error keeps existing Orca sessions intact (no flicker / wipe).
            orca_rpc_mode["mode"] = "drop"
            sessions_drop = current_status()
            expect("Orca RPC drop keeps existing sessions",
                   sorted(r["kind"] for r in sessions_drop if r["tool"] == "orca"),
                   ["running", "unread", "waiting", "waiting"])
            orca_rpc_mode["mode"] = "error"
            sessions_err = current_status()
            expect("Orca RPC error keeps existing sessions",
                   sorted(r["kind"] for r in sessions_err if r["tool"] == "orca"),
                   ["running", "unread", "waiting", "waiting"])
            orca_rpc_mode["mode"] = "ok"

            # Round 2 #3: transient Orca DB read failure keeps cached dedup intact and writes no duplicate file.
            dup_codex_file = os.path.join(D, "codex-" + codex_managed.sid + ".json")
            if os.path.exists(dup_codex_file):
                os.remove(dup_codex_file)
            with patch.object(status.Orca, "_db_rows", return_value=None):
                db_fail_keys = {r["key"] for r in current_status()}
            expect("Orca DB read failure keeps cached dedup",
                   db_fail_keys & {"codex-" + codex_managed.sid, "antigravity-" + agy_managed.sid}, set())
            expect("Orca DB read failure does not persist duplicate Codex record",
                   os.path.exists(dup_codex_file), False)

            # Rework #4: Mark read sticks even after >24h while still listed in Orca.
            status.cmd_seen_all()
            expect("Orca local Mark read sticks", any(r["key"] == "orca-unread" for r in current_status()), False)
            unread_path = os.path.join(D, "orca-unread.json")
            with open(unread_path) as f:
                aged = json.load(f)
            aged["updated_at"] = aged["seen_at"] = time.time() - status.RECENT - 3600
            with open(unread_path, "w") as f:
                json.dump(aged, f)
            expect("Orca aged read record is not cleaned while listed",
                   any(r["key"] == "orca-unread" for r in current_status()), False)
            expect("Orca aged read record still exists on second scan",
                   (os.path.exists(unread_path), any(r["key"] == "orca-unread" for r in current_status())),
                   (True, False))

            orca_rows[3]["activity"]["unread"] = False
            current_status()
            orca_rows[3]["activity"]["unread"] = True
            expect("Orca can mark it unread again", any(r["key"] == "orca-unread" for r in current_status()), True)
            with patch.object(status.subprocess, "run"):
                status.cmd_open("orca-run")
                status.cmd_open("orca-blocked")
            expect("Orca chat and live terminal jump",
                   [m for m, _ in orca_methods[-4:]],
                   ["session.tabs.list", "session.tabs.activate", "terminal.resolvePane", "terminal.focus"])

            # Observed completion -> unread without verdict; interrupted only applies to done (round 2 #4).
            orca_rows[0].update(state="done", stateStartedAt=orca_now + 1000)
            expect("Orca observed completion is unread without a verdict",
                   next(r["kind"] for r in current_status() if r["key"] == "orca-run"), "unread")
            orca_rows[0].update(state="working", interrupted=True, stateStartedAt=orca_now + 2000)
            expect("Orca working with stale interrupted flag stays running",
                   next(r["kind"] for r in current_status() if r["key"] == "orca-run"), "running")
            orca_rows[0].update(state="done", interrupted=True, stateStartedAt=orca_now + 3000,
                                activity={"listed": True, "unread": True})
            expect("Orca running -> interrupted becomes hidden",
                   any(r["key"] == "orca-run" for r in current_status()), False)

            # Round 2 #5: stale concurrent row with stateStartedAt < rec["since"] is ignored.
            orca_rows[0].update(state="done", interrupted=False, stateStartedAt=orca_now + 4000,
                                activity={"listed": True, "unread": True})
            expect("Orca newer done is unread",
                   next(r["kind"] for r in current_status() if r["key"] == "orca-run"), "unread")
            status.cmd_seen_all()
            expect("Orca newer done marked read", any(r["key"] == "orca-run" for r in current_status()), False)
            stale_rows = [dict(orca_rows[0], state="working", stateStartedAt=orca_now + 1000)] + orca_rows[1:]
            with status.Lock():
                status.collect(stale_rows)
            run_rec = status.load("orca-run")
            expect("Orca stale concurrent row does not revert state or seen",
                   (run_rec["state"], run_rec["seen"], run_rec["since"]),
                   ("done", True, (orca_now + 4000) / 1000))

            # Prepare round 2 #1: mark orca-unread read and age >24h before simulating Orca quit & restart.
            status.cmd_seen_all()
            with open(unread_path) as f:
                aged = json.load(f)
            aged["updated_at"] = aged["seen_at"] = time.time() - status.RECENT - 3600
            with open(unread_path, "w") as f:
                json.dump(aged, f)
        finally:
            server.shutdown()
            thread.join()

    # Rework #5: cleanly closed SQLite (no -wal/-shm) keeps Orca-created Codex threads deduplicated offline.
    orca_domain.close()
    orca_hooks.close()
    domain_db = os.path.join(orca_dir, "agent-session-domain.db")
    expect("Orca clean close removes WAL", os.path.exists(domain_db + "-wal"), False)
    offline_sessions = current_status()
    expect("Orca installed but offline hides stale statuses",
           any(r["tool"] == "orca" for r in offline_sessions), False)
    expect("Orca offline still deduplicates Orca-created Codex thread",
           "codex-" + codex_managed.sid in {r["key"] for r in offline_sessions}, False)
    expect("Orca offline still shows resumed Codex thread",
           "codex-" + codex_resumed.sid in {r["key"] for r in offline_sessions}, True)

    # Round 2 #3 (real filesystem): -wal without -shm returns None and falls back to .orca-managed cache.
    open(domain_db + "-wal", "w").close()
    expect("Orca WAL without SHM triggers read-failure fallback",
           status.Orca._db_rows("agent-session-domain.db", "SELECT 1"), None)
    expect("Orca WAL without SHM still deduplicates via cache",
           "codex-" + codex_managed.sid in {r["key"] for r in current_status()}, False)
    os.remove(domain_db + "-wal")

    # Round 2 #1: after >24h offline quit + Orca restart, previously read session stays read (not unread).
    os.remove(orca_endpoint)
    with socketserver.UnixStreamServer(orca_endpoint, OrcaRuntime) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            restarted = current_status()
            expect("Orca aged read session stays read after Orca quit and restart",
                   any(r["key"] == "orca-unread" for r in restarted), False)
        finally:
            server.shutdown()
            thread.join()

shutil.rmtree(D, ignore_errors=True)
print("%d failed" % len(FAILED) if FAILED else "all passed")
sys.exit(1 if FAILED else 0)

import io
import json
import os
import tempfile
import time
import unittest

import codex as cx

CODEX = r"C:\Program Files\WindowsApps\OpenAI.Codex_1.0_x64__x\app\resources\codex.exe"
CLAUDE = 100


class Calls(unittest.TestCase):
    def test_a_model_run_is_a_call(self):
        for argv in (["codex", "exec", "-"], ["codex", "e", "hi"], ["codex"], ["codex", "fix the bug"],
                     ["codex", "-c", 'model_reasoning_effort="low"', "exec", "--json", "-"],
                     ["codex", "-m", "gpt", "-C", "D:/x", "review"], ["codex", "resume", "--last"],
                     ["codex", "--search", "exec", "-"]):
            self.assertTrue(cx.is_call(argv), argv)

    def test_its_other_commands_are_not(self):
        for argv in (["codex", "app-server"], ["codex", "mcp-server"], ["codex", "login", "status"],
                     ["codex", "--version"], ["codex", "-V"], ["codex", "exec", "--help"],
                     ["codex", "-c", "x=1", "app-server"], ["codex", "mcp", "list"], ["codex", "update"],
                     ["codex", "doctor"], ["codex", "exec-server"], ["codex", "plugin", "install", "x"],
                     ["codex", "remote-control"], ["codex", "agents"], ["codex", "--remote", "ws://h:1", "app-server"],
                     ["codex", "--env", "prod", "app-server"]):
            self.assertFalse(cx.is_call(argv), argv)

    def test_a_value_is_not_taken_for_a_command(self):
        # "login" here is -p's profile name, then a call follows.
        self.assertTrue(cx.is_call(["codex", "-p", "login", "exec", "-"]))
        self.assertFalse(cx.is_call(["codex", "-p", "exec", "login"]))


class Tree:
    """A process table for the watch: pid -> (image, parent, started) and
    pid -> argv, changed by the test as time goes."""

    def __init__(self):
        self.procs = {CLAUDE: (r"C:\x\claude.exe", 1, 10), 1: (r"C:\Windows\explorer.exe", 0, 1)}
        self.argv = {}
        self.codes = {}  # pid -> its exit code once it has ended
        self.closed = []
        self.now = 0.0
        self.asked = []

    def add(self, pid, image, parent, argv=(), started=None):
        self.procs[pid] = (image, parent, started if started is not None else 100 + pid)
        self.argv[pid] = list(argv)

    def watch(self):
        def ask(pid):
            self.asked.append(pid)
            return self.procs.get(pid)

        tree = self

        class Hold:
            def __init__(self, pid):
                self.pid = pid

            def code(self):
                return tree.codes.get(self.pid)

            def close(self):
                tree.closed.append(self.pid)

        return cx.Watch(CLAUDE, lambda: list(self.procs), ask, lambda pid: self.argv.get(pid, []), lambda: self.now, Hold)

    def end(self, pid, code):
        del self.procs[pid]
        self.codes[pid] = code


class Watching(unittest.TestCase):
    def setUp(self):
        self.tree = Tree()
        self.watch = self.tree.watch()

    def at(self, seconds):
        self.tree.now = seconds
        return self.watch.scan()

    def test_a_call_through_a_wrapper_comes_after_a_second_and_goes_after_its_linger(self):
        self.tree.add(200, r"C:\Git\bin\bash.exe", CLAUDE)
        self.tree.add(201, r"C:\node\node.exe", 200)
        self.tree.add(202, CODEX, 201, ["codex", "exec", "-"])
        self.assertFalse(self.at(0.0))
        self.assertFalse(self.at(0.5))
        self.assertTrue(self.at(1.0))
        self.assertEqual(self.watch.since, 1.0)
        self.assertEqual(self.watch.exe, CODEX)
        del self.tree.procs[202]
        self.assertFalse(self.at(2.0))
        self.assertEqual(self.watch.ended, 2.0)
        self.assertIsNotNone(self.watch.since)  # lingering: the next call may follow
        self.at(2.0 + cx.LINGER_S)
        self.assertIsNone(self.watch.since)

    def test_the_next_call_within_the_linger_is_the_same_visit(self):
        self.tree.add(202, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.at(0.0)
        self.at(1.0)
        del self.tree.procs[202]
        self.at(2.0)
        self.tree.add(203, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.at(2.5)
        self.assertTrue(self.at(3.5))
        self.assertEqual(self.watch.since, 1.0)
        self.assertIsNone(self.watch.ended)

    def test_a_blip_does_not_count(self):
        self.tree.add(202, CODEX, CLAUDE, ["codex", "--version"])
        self.tree.add(203, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.at(0.0)
        del self.tree.procs[203]
        self.at(0.6)
        self.assertFalse(self.at(5.0))
        self.assertIsNone(self.watch.since)

    def test_not_under_her_claude_code_is_not_hers(self):
        self.tree.add(300, r"C:\x\claude.exe", 1)
        self.tree.add(301, CODEX, 300, ["codex", "exec", "-"])  # another session's
        self.tree.add(302, CODEX, 1, ["codex"])  # one you started yourself
        self.at(0.0)
        self.assertFalse(self.at(2.0))

    def test_codex_children_are_its_own(self):
        self.tree.add(202, CODEX, CLAUDE, ["codex", "app-server"])
        self.tree.add(203, CODEX, 202, ["codex", "exec", "-"])  # started by the server, not by Claude
        self.at(0.0)
        self.assertFalse(self.at(2.0))

    def test_a_pid_used_again_is_not_a_parent(self):
        # 400's parent was a process whose pid Claude Code's shell has now:
        # it started after 400 did, so it cannot be its parent.
        self.tree.add(200, r"C:\Git\bin\bash.exe", CLAUDE, started=900)
        self.tree.add(400, CODEX, 200, ["codex", "exec", "-"], started=500)
        self.at(0.0)
        self.assertFalse(self.at(2.0))

    def test_the_mod_can_say_so_too(self):
        self.assertTrue(self.watch.scan(also=True))

    def test_each_process_is_asked_about_once_and_a_running_call_every_scan(self):
        self.tree.add(202, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.tree.add(203, r"C:\x\notepad.exe", 1)
        for second in range(5):
            self.at(float(second))
        self.assertEqual(sorted(p for p in self.tree.asked if p != 202), [1, CLAUDE, 203])
        self.assertEqual(self.tree.asked.count(202), 5)  # its start time, checked at every scan
        del self.tree.procs[202]
        self.at(6.0)
        self.assertNotIn(202, self.watch.known)

    def test_a_call_that_ends_badly_fails_the_visit(self):
        self.tree.add(202, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.at(0.0)
        self.at(1.0)
        self.tree.end(202, 1)
        self.at(2.0)
        self.assertTrue(self.watch.failed)
        self.assertEqual(self.tree.closed, [202])
        self.at(2.0 + cx.LINGER_S)
        self.assertIsNone(self.watch.since)
        self.assertTrue(self.watch.failed)  # still known as the guest leaves

    def test_a_retry_that_works_puts_it_right_and_a_new_visit_starts_unfailed(self):
        self.tree.add(202, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.at(0.0)
        self.at(1.0)
        self.tree.end(202, 1)
        self.at(1.5)
        self.tree.add(203, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.at(2.0)
        self.at(3.0)
        self.tree.end(203, 0)
        self.at(4.0)
        self.assertFalse(self.watch.failed)
        self.tree.add(204, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.tree.add(205, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.at(7.0)
        self.at(9.0)
        self.at(10.0)
        self.tree.end(204, 3)
        self.at(11.0)
        self.assertTrue(self.watch.failed)
        self.at(11.0 + cx.LINGER_S)
        self.tree.end(205, 0)
        self.at(13.0)
        self.at(14.0 + cx.LINGER_S)
        self.assertFalse(self.watch.failed)  # the last to end worked

    def test_only_a_call_that_counted_can_fail_and_an_unknown_code_is_not_a_failure(self):
        self.tree.add(202, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.at(0.0)
        self.tree.end(202, 1)  # gone before it counted: no guest, nothing failed
        self.at(0.5)
        self.assertFalse(self.watch.failed)
        self.tree.add(203, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.at(1.0)
        self.at(2.0)
        del self.tree.procs[203]  # its code could not be read
        self.at(3.0)
        self.assertFalse(self.watch.failed)

    def test_a_pid_given_to_another_program_while_she_was_away_is_not_codex(self):
        self.tree.add(202, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.tree.add(300, r"C:\x\chrome.exe", 1)
        self.at(0.0)
        self.at(1.0)
        self.watch.forget()  # hidden, or the screen locked
        # Meanwhile the call ended and Windows reused both pids.
        self.tree.procs[202] = (r"C:\x\notepad.exe", 1, 5000)
        self.tree.add(300, CODEX, CLAUDE, ["codex", "exec", "-"], started=6000)
        self.at(3600.0)
        self.at(3601.0)
        self.assertEqual(self.watch.running(), [300])

    def test_a_gap_in_scans_alone_asks_everything_again(self):
        self.tree.add(202, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.at(0.0)
        self.at(1.0)
        self.tree.procs[202] = (r"C:\x\notepad.exe", 1, 5000)
        self.at(1.0 + cx.GAP_S + 1)
        self.assertFalse(self.at(3.0 + cx.GAP_S + cx.LINGER_S))

    def test_a_pid_reused_between_two_scans_is_caught_by_its_start_time(self):
        self.tree.add(202, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.at(0.0)
        self.assertTrue(self.at(1.0))
        self.tree.procs[202] = (CODEX, 1, 9999)  # a codex.exe the user started, same pid
        self.tree.argv[202] = ["codex"]
        self.assertFalse(self.at(2.0))
        self.assertEqual(self.tree.closed, [202])

    def test_its_limits_can_be_read_with_an_mcp_server(self):
        self.tree.add(202, CODEX, CLAUDE, ["codex", "mcp-server"])
        self.at(0.0)
        self.assertFalse(self.at(2.0))
        self.assertEqual(self.watch.exe, CODEX)

    def test_the_card_counts_from_when_the_call_began(self):
        filetime = 116_444_736_000_000_000 + 1_000_000 * 10_000  # epoch ms 1 000 000
        self.tree.add(202, CODEX, CLAUDE, ["codex", "exec", "-"], started=filetime)
        self.at(0.0)
        self.at(1.0)
        self.assertEqual(self.watch.started_ms, 1_000_000)

    def test_forget_drops_the_visit(self):
        self.tree.add(202, CODEX, CLAUDE, ["codex", "exec", "-"])
        self.at(0.0)
        self.at(1.0)
        self.watch.forget()
        self.assertIsNone(self.watch.since)


ANSWER = {"rateLimits": {"limitId": "codex", "primary": {"usedPercent": 34, "windowDurationMins": 300, "resetsAt": 2000},
                         "secondary": {"usedPercent": 12.5, "windowDurationMins": 10080, "resetsAt": 9000},
                         "credits": {"balance": "0"}, "planType": "plus"}}


class Server:
    """A stand-in `codex app-server`: answers what it was asked, line by line."""

    def __init__(self, lines):
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO("".join(json.dumps(m) + "\n" for m in lines).encode())
        self.killed = False

    def kill(self):
        self.killed = True


class Limits(unittest.TestCase):
    def test_the_plan_and_two_windows_nothing_else(self):
        self.assertEqual(cx.limits_of(ANSWER), {"plan": "plus", "fiveHour": {"percent": 34, "resetsAt": 2000},
                                                "weekly": {"percent": 12.5, "resetsAt": 9000}})
        self.assertEqual(cx.limits_of({}), {"plan": None, "fiveHour": None, "weekly": None})

    def test_asked_through_app_server(self):
        server = Server([{"id": 1, "result": {}}, {"method": "remoteControl/status/changed", "params": {}},
                         {"id": 2, "result": ANSWER}])
        limits = cx.ask_limits(CODEX, start=lambda: server)
        self.assertEqual(limits["fiveHour"]["percent"], 34)
        self.assertTrue(server.killed)
        sent = [json.loads(line) for line in server.stdin.getvalue().decode().splitlines()]
        self.assertEqual([m.get("method") for m in sent], ["initialize", "initialized", "account/rateLimits/read"])

    def test_a_server_that_hangs_is_stopped(self):
        read, write = os.pipe()

        class Hung(Server):
            def __init__(self):
                super().__init__([])
                self.stdout = os.fdopen(read, "rb")

        hung = Hung()
        try:
            self.assertIsNone(cx.ask_limits(CODEX, timeout=0.2, start=lambda: hung))
            self.assertTrue(hung.killed)
        finally:
            os.close(write)  # the reader sees the end and lets go
            time.sleep(0.05)
            hung.stdout.close()

    def test_a_bad_at_in_the_file_does_not_stop_reads_for_good(self):
        path = os.path.join(tempfile.mkdtemp(), cx.FILE)
        cx.write_file(path, {"at": "soon"})
        self.assertTrue(cx.refresh(path, CODEX, now=lambda: 5, ask=lambda exe: cx.limits_of(ANSWER)))

    def test_a_write_windows_refuses_leaves_nothing_behind(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, cx.FILE)
        os.makedirs(path)  # a folder where the file goes: the swap fails
        self.assertFalse(cx.write_file(path, {"at": 1}))
        self.assertEqual(os.listdir(folder), [cx.FILE])

    def test_no_answer_is_none(self):
        self.assertIsNone(cx.ask_limits(CODEX, start=lambda: Server([{"id": 2, "error": {"message": "no"}}])))
        self.assertIsNone(cx.ask_limits(CODEX, start=lambda: (_ for _ in ()).throw(OSError())))

    def test_read_at_most_once_a_minute_across_mascots(self):
        path = os.path.join(tempfile.mkdtemp(), cx.FILE)
        asked = []

        def ask(exe):
            asked.append(exe)
            return cx.limits_of(ANSWER)

        self.assertTrue(cx.refresh(path, CODEX, now=lambda: 1000, ask=ask))
        self.assertEqual(cx.read_file(path)["weekly"]["percent"], 12.5)
        self.assertFalse(cx.refresh(path, CODEX, now=lambda: 1000 + cx.READ_EVERY_S - 1, ask=ask))
        self.assertTrue(cx.refresh(path, CODEX, now=lambda: 1000 + cx.READ_EVERY_S, ask=ask))
        self.assertEqual(len(asked), 2)
        self.assertFalse(cx.refresh(path, None, now=lambda: 9999, ask=ask))

    def test_near_a_limit_until_it_resets(self):
        limits = {"fiveHour": {"percent": 93, "resetsAt": 2000}, "weekly": {"percent": 10, "resetsAt": 9000}}
        self.assertTrue(cx.near(limits, 1500, 90))
        self.assertFalse(cx.near(limits, 2500, 90))
        self.assertFalse(cx.near({}, 0, 90))


class Card(unittest.TestCase):
    LIMITS = {"fiveHour": {"percent": 34.4, "resetsAt": 2000}, "weekly": {"percent": 12, "resetsAt": 9000}}

    def test_while_it_works_and_after(self):
        # "used", said once: Codex's own pages count what is left.
        self.assertEqual(cx.card_line(self.LIMITS, 1_000_000, 1_080_000),
                         "Codex: thinking 1m 20s \u00b7 used 5h 34% \u00b7 week 12%")
        self.assertEqual(cx.card_line(self.LIMITS, 1_000_000, 1_009_000),
                         "Codex: thinking 9s \u00b7 used 5h 34% \u00b7 week 12%")
        self.assertEqual(cx.card_line(self.LIMITS, None, 1_000_000), "Codex used: 5h 34% \u00b7 week 12%")
        self.assertEqual(cx.card_line({}, 1_000_000, 1_002_000), "Codex: thinking 2s")
        self.assertIsNone(cx.card_line({}, None, 0))

    def test_a_failed_call_says_so_once_it_is_over(self):
        self.assertEqual(cx.card_line(self.LIMITS, None, 1_000_000, failed=True),
                         "Codex: last call failed \u00b7 used 5h 34% \u00b7 week 12%")
        self.assertEqual(cx.card_line({}, 1_000_000, 1_002_000, failed=True), "Codex: thinking 2s")
        self.assertEqual(cx.card_line({}, None, 0, failed=True), "Codex: last call failed")

    def test_a_reset_window_counts_for_nothing(self):
        self.assertEqual(cx.card_line(self.LIMITS, None, 3_000_000), "Codex used: 5h 0% \u00b7 week 12%")

    def test_a_window_nearly_used_says_when_it_resets(self):
        now_s = 1_800_000_000
        soon, later = now_s + 2 * 3600, now_s + 3 * 86400
        limits = {"fiveHour": {"percent": 85, "resetsAt": soon}, "weekly": {"percent": 70, "resetsAt": later}}
        at = lambda epoch, form: time.strftime(form, time.localtime(epoch))
        self.assertEqual(cx.card_line(limits, None, now_s * 1000),
                         f"Codex used: 5h 85% (resets {at(soon, '%H:%M')}) \u00b7 week 70% (resets {at(later, '%a %H:%M')})")
        limits["weekly"]["percent"] = 69
        self.assertTrue(cx.card_line(limits, None, now_s * 1000).endswith("\u00b7 week 69%"))

    def test_limits_go_stale_after_a_minute(self):
        self.assertTrue(cx.stale({}, 1000))
        self.assertTrue(cx.stale({"at": "soon"}, 1000))
        self.assertFalse(cx.stale({"at": 1000 - cx.READ_EVERY_S + 1}, 1000))
        self.assertTrue(cx.stale({"at": 1000 - cx.READ_EVERY_S}, 1000))


@unittest.skipUnless(os.name == "nt", "Windows")
class System(unittest.TestCase):
    def test_this_process_can_be_asked_about(self):
        image, parent, started = cx.facts(os.getpid())
        self.assertTrue(image.lower().endswith(".exe"))
        self.assertEqual(parent, os.getppid())
        self.assertGreater(started, 0)
        self.assertIn(os.getpid(), cx.pids())
        self.assertIn(os.getpid(), cx.pids(4))  # its list grows until every pid fits
        self.assertTrue(cx.command_line(os.getpid())[0].lower().endswith((".exe", "python", "pythonw")))

    def test_an_ended_process_keeps_its_code_while_held(self):
        import subprocess
        child = subprocess.Popen(["cmd", "/c", "exit 3"])
        held = cx.Held(child.pid)
        child.wait()
        self.assertEqual(held.code(), 3)
        held.close()
        self.assertIsNone(held.code())


if __name__ == "__main__":
    unittest.main()

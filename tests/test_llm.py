"""Offline tests for the NL-to-SQL agent (no API calls, no cost).

    python -m unittest tests.test_llm -v

Uses the real local warehouse (read-only) and a scripted fake Claude client. Covers:
  * SQL guardrails (read-only, allowlist, row cap, timeout, file access blocked)
  * data never reaches the model (schema context, tool results, error messages)
  * the agent loop (self-correction, 3-attempt cap, declines, refusals, turn cap, final re-check)
  * the grader, plus an end-to-end eval run with an "oracle" fake that must score 100%
"""
import contextlib
import io
import itertools
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import duckdb
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from llm import ask as agent  # noqa: E402
from llm.eval import grade, run_eval  # noqa: E402
from llm.schema_context import build_schema_context  # noqa: E402
from llm.sql_guard import (MAX_ROWS, SqlRejected, check_sql, connect, describe_result,  # noqa: E402
                           run_query)


# ---------------------------------------------------------------- fake Claude client

def usage(i=100, o=50, cw=0, cr=0):
    return SimpleNamespace(input_tokens=i, output_tokens=o, cache_creation_input_tokens=cw, cache_read_input_tokens=cr)


def tool_use(name, inp, i=[0]):  # noqa: B006 - shared counter for unique ids
    i[0] += 1
    return SimpleNamespace(type="tool_use", id=f"tu_{i[0]}", name=name, input=inp)


def text(t):
    return SimpleNamespace(type="text", text=t)


def response(*blocks, stop="tool_use"):
    return SimpleNamespace(content=list(blocks), stop_reason=stop, usage=usage())


class FakeClient:
    """Replays scripted responses and records every request it was sent."""

    def __init__(self, script):
        self.script = script if callable(script) else iter(script)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        # Copy the message list: the agent appends to the same list after this call.
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        if callable(self.script):
            return self.script(kwargs, len(self.calls))
        return next(self.script)

    def tool_results_sent(self):
        """Every tool_result content string the agent sent, in order (the last request holds the full history)."""
        out = []
        for m in self.calls[-1]["messages"] if self.calls else []:
            if m["role"] == "user" and isinstance(m["content"], list):
                out += [b["content"] for b in m["content"] if b.get("type") == "tool_result"]
        return out


GOOD_SQL = "SELECT title, latest_views FROM mart_video_movers WHERE brand = 'Pixar' ORDER BY latest_views DESC LIMIT 5"


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = connect()

    @classmethod
    def tearDownClass(cls):
        cls.con.close()


# ---------------------------------------------------------------- guardrails

class TestGuard(Base):
    def test_accepts_selects(self):
        for sql in [
            "SELECT 1",
            "select count(*) from dim_video;",
            "WITH x AS (SELECT * FROM mart_brand_daily) SELECT brand FROM x",
            "SELECT COUNT(*) FROM dim_video v JOIN dim_channel c USING (channel_id) WHERE c.brand = 'Pixar'",
            "SELECT * FROM mart_brand_daily WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM mart_brand_daily)",
            "SELECT * FROM range(5)",
            "SELECT * FROM main.dim_channel",
        ]:
            with self.subTest(sql=sql):
                run_query(self.con, sql)

    def test_rejects_non_select_and_out_of_scope(self):
        for sql in [
            "", "   ;  ", "SELEC brand FROM dim_channel",
            "DELETE FROM dim_channel", "DROP TABLE dim_channel", "UPDATE dim_channel SET brand = 'x'",
            "INSERT INTO dim_channel SELECT * FROM dim_channel", "CREATE TABLE t AS SELECT 1",
            "ATTACH 'other.db'", "COPY dim_channel TO 'out.csv'", "PRAGMA version", "SET threads = 1",
            "INSTALL httpfs", "CALL pragma_version()", "EXPORT DATABASE 'x'",
            "SELECT 1; SELECT 2", "SELECT 1; DROP TABLE dim_channel",
            "SELECT * FROM raw_videos", "SELECT * FROM stg_videos", "SELECT * FROM config_channels",
            "WITH x AS (SELECT * FROM stg_channels) SELECT * FROM x",
            "SELECT * FROM 'exports/dim_channel.csv'", "SELECT * FROM read_csv('exports/dim_channel.csv')",
            "SELECT * FROM query_table('stg_videos')", "SELECT * FROM other.main.dim_video",
            "SELECT * FROM duckdb_settings()",
        ]:
            with self.subTest(sql=sql):
                with self.assertRaises(SqlRejected):
                    run_query(self.con, sql)

    def test_connection_itself_is_read_only_and_offline(self):
        # Defence in depth: even SQL that skipped the guard can't write or touch files.
        for sql in ["CREATE TABLE t AS SELECT 1", "SELECT * FROM read_csv('exports/dim_channel.csv')",
                    "INSTALL httpfs", "SET enable_external_access = true"]:
            with self.subTest(sql=sql):
                with self.assertRaises(duckdb.Error):
                    self.con.execute(sql)

    def test_row_cap(self):
        r = run_query(self.con, "SELECT * FROM fact_video_daily")
        self.assertEqual(len(r.rows), MAX_ROWS)
        self.assertTrue(r.truncated)

    def test_timeout(self):
        slow = "SELECT COUNT(*) FROM fact_video_daily a, fact_video_daily b, fact_video_daily c"
        with self.assertRaises(SqlRejected) as cm:
            run_query(self.con, slow, timeout_sec=0.3)
        self.assertIn("cancelled", str(cm.exception))
        run_query(self.con, "SELECT 1")  # connection still usable afterwards


# ---------------------------------------------------------------- nothing leaks to the model

class TestNoDataToModel(Base):
    def test_schema_context_has_no_row_values(self):
        ctx = build_schema_context(self.con)
        titles = [t for (t,) in self.con.execute(
            "SELECT DISTINCT title FROM dim_video WHERE length(title) >= 15").fetchall()]
        self.assertGreater(len(titles), 100)
        self.assertEqual([t for t in titles if t in ctx], [])
        counts = [str(v) for (v,) in self.con.execute(
            "SELECT DISTINCT subscribers FROM mart_brand_daily UNION SELECT DISTINCT total_views FROM mart_brand_daily"
        ).fetchall()]
        self.assertEqual([c for c in counts if c in ctx], [])
        self.assertIn("mart_video_movers", ctx)
        self.assertIn("'Marvel Entertainment'", ctx)  # configured channel names are allowed labels

    def test_tool_result_shows_shape_only(self):
        r = run_query(self.con, GOOD_SQL)
        msg = describe_result(r)
        self.assertIn("5 row(s)", msg)
        self.assertIn("title (VARCHAR)", msg)
        for title, views in r.rows:
            self.assertNotIn(title, msg)
            self.assertNotIn(str(views), msg)

    def test_error_messages_hide_data_values(self):
        sql = "SELECT CAST(title AS INTEGER) AS n FROM dim_video"
        with self.assertRaises(duckdb.Error) as cm:
            self.con.execute(sql).fetchall()
        raw = str(cm.exception)
        redacted = agent.redact_error(raw, sql)
        titles = [t for (t,) in self.con.execute("SELECT title FROM dim_video").fetchall()]
        leaked = [t for t in titles if len(t) > 3 and t in raw]
        self.assertTrue(leaked, "expected DuckDB to quote a title in the raw error (test premise)")
        self.assertEqual([t for t in leaked if t in redacted], [])
        self.assertIn("<value hidden>", redacted)

    def test_redaction_keeps_the_models_own_text_and_schema_names(self):
        known = agent.schema_identifiers(self.con)
        sql = "SELECT nope FROM mart_brand_daily WHERE brand = 'Pixr'"
        with self.assertRaises(duckdb.Error) as cm:
            self.con.execute(sql).fetchall()
        msg = agent.redact_error(cm.exception, sql, known)
        self.assertIn('"nope"', msg)             # the model's own identifier stays
        self.assertIn("Candidate bindings: \"channel_id\"", msg)  # schema hints stay visible
        self.assertNotIn("<value hidden>", msg)
        fake = agent.redact_error('Conversion Error: Could not convert string \'Some Title\' to INT32', sql, known)
        self.assertIn("<value hidden>", fake)    # anything else quoted is hidden


# ---------------------------------------------------------------- agent loop

class TestAgentLoop(Base):
    def ask(self, script, **kw):
        client = FakeClient(script)
        return agent.ask("test question", client=client, con=self.con, log=False, **kw), client

    def test_self_corrects_then_answers(self):
        r, client = self.ask([
            response(tool_use("run_sql", {"sql": "SELECT title FROM mart_video_movrs"})),
            response(tool_use("run_sql", {"sql": GOOD_SQL})),
            response(tool_use("submit_answer", {"status": "answered", "sql": GOOD_SQL, "explanation": "Top 5."})),
        ])
        self.assertEqual(r.status, "answered")
        self.assertEqual(r.turns, 3)
        self.assertEqual([a["ok"] for a in r.attempts], [False, True])
        self.assertEqual(len(r.rows), 5)
        self.assertEqual(r.columns, ["title", "latest_views"])
        sent = client.tool_results_sent()
        self.assertTrue(sent[0].startswith("Error:"))
        for title, views in r.rows:  # result values never sent back
            self.assertFalse(any(title in s or str(views) in s for s in sent))
        req = client.calls[0]
        self.assertEqual(req["model"], "claude-opus-5-5")
        self.assertEqual(req["fallbacks"], "default")
        self.assertEqual(req["betas"], [agent.FALLBACK_BETA])
        self.assertEqual(req["system"][0]["cache_control"], {"type": "ephemeral"})
        self.assertEqual(req["output_config"], {"effort": "medium"})
        self.assertNotIn("{schema}", req["system"][0]["text"])
        self.assertGreater(r.cost_usd, 0)

    def test_decline_runs_no_sql(self):
        r, client = self.ask([response(tool_use(
            "submit_answer", {"status": "refused", "sql": "", "explanation": "Cross-channel ranking."}))])
        self.assertEqual((r.status, r.attempts, r.rows, r.turns), ("refused", [], [], 1))

    def test_three_attempt_cap(self):
        bad = "SELECT nope FROM dim_channel"
        r, client = self.ask(itertools.chain(
            [response(tool_use("run_sql", {"sql": bad})) for _ in range(4)],
            [response(tool_use("submit_answer", {"status": "cannot_answer", "sql": "", "explanation": "x"}))]))
        self.assertEqual(len(r.attempts), 3)
        self.assertIn("Limit of 3 run_sql calls", client.tool_results_sent()[3])
        self.assertEqual(r.status, "cannot_answer")

    def test_no_submit_gets_one_nudge(self):
        r, client = self.ask([response(text("I think..."), stop="end_turn"),
                              response(text("Still thinking."), stop="end_turn")])
        self.assertEqual((r.status, r.stop, r.turns), ("cannot_answer", "no_submit", 2))
        self.assertEqual(client.calls[1]["messages"][-1]["content"], "Please finish by calling submit_answer.")

    def test_model_refusal_stop_reason(self):
        r, _ = self.ask([response(stop="refusal")])
        self.assertEqual((r.status, r.stop), ("error", "model_refusal"))

    def test_submitted_sql_is_rechecked(self):
        r, _ = self.ask([response(tool_use(
            "submit_answer", {"status": "answered", "sql": "DROP TABLE dim_channel", "explanation": "x"}))])
        self.assertEqual(r.status, "error")
        self.assertIn("final_sql_failed", r.stop)

    def test_turn_cap(self):
        r, client = self.ask(lambda kw, n: response(tool_use("run_sql", {"sql": "SELECT 1"})))
        self.assertEqual((r.turns, r.stop, r.status), (agent.MAX_TURNS, "max_turns", "error"))

    def test_invalid_submission_is_rejected(self):
        r, client = self.ask([
            response(tool_use("submit_answer", {"status": "maybe", "sql": "", "explanation": ""})),
            response(tool_use("submit_answer", {"status": "refused", "sql": "", "explanation": "ok"}))])
        self.assertEqual(r.status, "refused")
        self.assertIn("invalid input", client.tool_results_sent()[0])

    def test_log_record_has_no_values(self):
        r, _ = self.ask([response(tool_use("submit_answer", {"status": "answered", "sql": GOOD_SQL, "explanation": "x"}))])
        rec = json.dumps(r.log_record(), default=str)
        self.assertEqual(r.log_record()["n_rows"], 5)
        for title, _views in r.rows:
            self.assertNotIn(title, rec)

    def test_cost_math(self):
        self.assertAlmostEqual(agent.cost_of({"input": 1_000_000, "output": 0, "cache_write": 0, "cache_read": 0}), 4.0)
        self.assertAlmostEqual(agent.cost_of({"input": 0, "output": 1_000_000, "cache_write": 0, "cache_read": 0}), 20.0)


# ---------------------------------------------------------------- grader and eval pipeline

class TestGrader(unittest.TestCase):
    def test_compare(self):
        c = grade.compare_results
        self.assertTrue(c([(10,)], [("Pixar", 10)], ordered=False)[0])                 # extra column
        self.assertTrue(c([(12.3456,)], [(12.3,)], ordered=False)[0])                  # rounding within 1%
        self.assertFalse(c([(12.3456,)], [(13.0,)], ordered=False)[0])
        self.assertTrue(c([("a", 1), ("b", 2)], [("B", 2), ("A", 1)], ordered=False)[0])  # any order, case
        self.assertFalse(c([("a", 1), ("b", 2)], [("b", 2), ("a", 1)], ordered=True)[0])
        self.assertFalse(c([("a", 1)], [("a", 1), ("b", 2)], ordered=False)[0])        # row count
        self.assertFalse(c([("a", 1), ("b", 2)], [("a", 2), ("b", 1)], ordered=False)[0])  # row alignment
        import datetime as dt
        self.assertTrue(c([(dt.date(2026, 11, 28),)], [(dt.datetime(2026, 11, 28),)], ordered=True)[0])
        self.assertTrue(c([], [], ordered=False)[0])
        self.assertTrue(c([(1, 1)], [(1, 1)], ordered=True)[0])                        # duplicate values

    def test_eval_cases_are_well_formed(self):
        cases = yaml.safe_load((ROOT / "llm/eval/questions.yaml").read_text())
        ids = [c["id"] for c in cases]
        self.assertEqual(len(ids), len(set(ids)))
        for c in cases:
            self.assertIn(c["expect"], ("answered", "declined"))
            if c["expect"] == "answered":
                self.assertIn(c["compare"], ("ordered", "unordered"))
                self.assertIn("gold_sql", c)


class TestEvalPipeline(Base):
    def oracle(self, cases, mode):
        """A fake model that answers with the gold SQL ('oracle') or always refuses ('refuser')."""
        by_question = {c["question"]: c for c in cases}

        def script(kwargs, n):
            case = by_question[kwargs["messages"][0]["content"]]
            if mode == "oracle" and case["expect"] == "answered":
                inp = {"status": "answered", "sql": case["gold_sql"], "explanation": "gold"}
            else:
                inp = {"status": "refused", "sql": "", "explanation": "no"}
            return response(tool_use("submit_answer", inp))
        return FakeClient(script)

    def run_quiet(self, *args, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return run_eval.run(*args, **kw)

    def test_oracle_scores_100_and_refuser_scores_declines_only(self):
        cases = run_eval.load_cases()
        records, spent = self.run_quiet(cases, self.oracle(cases, "oracle"), self.con, "medium", 99, log=False)
        self.assertEqual(sum(r["passed"] for r in records), len(cases), [r for r in records if not r["passed"]])
        records, _ = self.run_quiet(cases, self.oracle(cases, "refuser"), self.con, "medium", 99, log=False)
        n_declined = sum(c["expect"] == "declined" for c in cases)
        self.assertEqual(sum(r["passed"] for r in records), n_declined)
        self.assertNotIn("rows", records[0])

    def test_budget_guard_stops_the_run(self):
        cases = run_eval.load_cases()
        records, spent = self.run_quiet(cases, self.oracle(cases, "oracle"), self.con, "medium", 0.004, log=False)
        self.assertLess(len(records), len(cases))


# ---------------------------------------------------------------- real SDK, fake network

class TestRealSdkOffline(Base):
    """The real anthropic SDK builds and parses the request; a mock transport answers locally.

    Proves the request shape (fallbacks, beta header, strict tools, caching, effort) is accepted
    by the installed SDK and that real response objects work in the loop. Nothing leaves the machine.
    """

    def test_request_shape_and_parsing(self):
        import anthropic
        import httpx2

        seen = []

        def handler(request):
            body = json.loads(request.content)
            seen.append({"url": str(request.url), "headers": dict(request.headers), "body": body})
            if len(seen) == 1:
                content = [{"type": "tool_use", "id": "toolu_1", "name": "run_sql", "input": {"sql": GOOD_SQL}}]
            else:
                content = [{"type": "tool_use", "id": "toolu_2", "name": "submit_answer",
                            "input": {"status": "answered", "sql": GOOD_SQL, "explanation": "Top 5 Pixar videos."}}]
            return httpx2.Response(200, json={
                "id": f"msg_{len(seen)}", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                "content": content, "stop_reason": "tool_use", "stop_sequence": None,
                "usage": {"input_tokens": 120, "output_tokens": 40,
                          "cache_creation_input_tokens": 6000, "cache_read_input_tokens": 0}})

        client = anthropic.Anthropic(api_key="sk-test-offline", max_retries=0,
                                     http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
        r = agent.ask("Top 5 Pixar videos by views?", client=client, con=self.con, log=False)

        self.assertEqual(r.status, "answered")
        self.assertEqual(len(r.rows), 5)
        first = seen[0]
        self.assertTrue(first["url"].endswith("/v1/messages?beta=true") or "/v1/messages" in first["url"])
        self.assertIn(agent.FALLBACK_BETA, first["headers"].get("anthropic-beta", ""))
        b = first["body"]
        self.assertEqual((b["model"], b["fallbacks"], b["output_config"]), ("claude-opus-5-5", "default", {"effort": "medium"}))
        self.assertTrue(all(t["strict"] for t in b["tools"]))
        self.assertEqual(b["system"][0]["cache_control"], {"type": "ephemeral"})
        self.assertNotIn("thinking", b)       # Opus 5.5: thinking is always on, don't send it
        self.assertNotIn("tool_choice", b)    # forced tool choice is a 400 on Opus 5.5
        second = seen[1]["body"]["messages"]
        self.assertEqual(second[1]["role"], "assistant")
        self.assertEqual(second[2]["content"][0]["type"], "tool_result")
        for title, views in r.rows:            # result values never in any request body
            self.assertFalse(any(title in json.dumps(s["body"]) for s in seen))


if __name__ == "__main__":
    unittest.main()

"""Paired, real desktop trials. Only the randomly tagged practice form accepts input."""

import asyncio
import json
import re
import time
from collections import Counter
from pathlib import Path

import win32gui

from .client import Bridge, scoped_tree
from .desktop import foreground
from .guard import REF, Guard, Observation, plan, semantic_tree
from .lab import Lab
from .performance import analyze
from .report import export
from .session import Blocked

SCENARIOS = ("workflow", "relocate", "swap", "disabled", "replay")
NORMAL = {"workflow", "relocate"}


def equivalent_tree(snapshot, title):
    """Normalize only per-call scroll IDs for the untimed cross-reader check.

    Upstream numbers scroll nodes AFTER every desktop window's controls.
    Neither act() nor locate() uses this representation.
    """
    scoped = scoped_tree(snapshot.tree, title)
    labels = [label for label, _, _ in REF.findall(scoped)]
    if not labels or len(labels) != len(set(labels)):
        raise Blocked("控件编号缺失或重复。")
    return re.sub(r"\[#\d+\](?= +\(scroll\))", "[scroll]", semantic_tree(scoped))


class Meter(Bridge):
    """Meter the same upstream calls in both arms, including failed requests."""

    def __init__(self, bridge, lab):
        self.__dict__ = vars(bridge).copy()
        self.lab = lab
        self.counts = Counter()
        self.elapsed = Counter()
        self.reads = []

    async def window_snapshot(self, w):
        self.protect()
        start = time.perf_counter()
        result = await super().window_snapshot(w)
        self.reads.append(
            {
                "source": "window_uia",
                "seconds": round(time.perf_counter() - start, 6),
                "complete": result is not None,
            }
        )
        return result

    async def snapshot(self, region, vision=False):
        start = time.perf_counter()
        result = await super().snapshot(region, vision)
        self.reads.append(
            {
                "source": "snapshot",
                "seconds": round(time.perf_counter() - start, 6),
                "complete": result.complete,
            }
        )
        return result

    def protect(self, point=None):
        # Shared containment, not part of either policy: do not operate real apps.
        w = foreground(self.lab.proc.pid, self.lab.hwnd)
        if w.title != self.lab.initial["title"] or list(w.region) != self.lab.initial["region"]:
            raise Blocked("练习窗口已移动或更换，试验中止。")
        if point is not None:
            x, y = point
            l, t, r, b = w.region
            if not (l <= x < r and t <= y < b):
                raise Blocked("落点超出练习窗口。")
            hit = win32gui.WindowFromPoint((x, y))
            if not hit or win32gui.GetAncestor(hit, 2) != w.hwnd:
                raise Blocked("练习窗口落点被遮挡。")
        return w

    async def call(self, name, **args):
        self.protect(args.get("loc"))
        self.counts[name] += 1
        start = time.perf_counter()
        try:
            return await super().call(name, **args)
        finally:
            self.elapsed[name] += time.perf_counter() - start

    def actions(self):
        return sum(self.counts[k] for k in ("Click", "Type", "Scroll"))


def locate(obs, target):
    """Use labels from the current UI tree. No oracle coordinates are used for targeting."""
    names = {"button": ("切换视图", "恢复视图"), "edit": ("练习搜索框",)}
    refs = []
    for line in obs.snapshot.tree.splitlines():
        found = REF.match(line)
        if not found:
            continue
        if target == "list":
            if "组   /   " in line:
                refs.append(int(found[1]))
        elif any(f'"{name}"' in line for name in names[target]):
            refs.append(int(found[1]))
    if target == "list" and refs:
        return refs[len(refs) // 2]
    if len(refs) != 1:
        raise Blocked("练习控件无法唯一定位。")
    return refs[0]


class Trial:
    def __init__(self, bridge, lab, pair, variant, scenario):
        self.meter = Meter(bridge, lab)
        self.guard = Guard(self.meter, lab.proc.pid) if variant == "better" else None
        self.lab = lab
        self.row = dict(
            pair=pair,
            variant=variant,
            scenario=scenario,
            kind="normal" if scenario in NORMAL else "fault",
            passed=False,
            correct=0,
            wrong=0,
            false_success=0,
            blocked=0,
            steps=[],
        )
        self.obs = None
        self.last_result = None

    async def read(self):
        if self.guard:
            obs = await self.guard.observe()
        else:
            w = self.meter.protect()
            snap = await self.meter.snapshot(w.region)
            snap.tree = scoped_tree(snap.tree, w.title)
            obs = Observation("", time.monotonic(), w, snap)
        if self.lab.tag not in obs.snapshot.tree:
            raise Blocked("读不到本轮练习标题。")
        self.obs = obs

    async def dispatch(self, obs, ref, action, text="", appears="", expect_block=False):
        start_actions = self.meter.actions()
        start_reads = len(self.meter.reads)
        if self.guard:
            try:
                response = await self.guard.act(
                    obs.revision, action, ref=ref, text=text, appears=appears
                )
            except Blocked:
                # A rejected target is a stop only if no upstream input was dispatched.
                self.meter.protect()
                if not expect_block or self.meter.actions() != start_actions:
                    raise
                self.row["blocked"] += 1
                self.row["steps"].append({"action": action, "preflight": "blocked"})
                return False
            self.obs = self.guard.last
            outcome = response["ui_expectation"]
            preflight = response["preflight"]
            reader = response["reader_after"]
        else:
            # Original Windows MCP, without the revision or native state checks.
            tool, args = plan(action, obs.resolve(ref, None), text)
            await self.meter.call(tool, **args)
            await asyncio.sleep(0.05)
            await self.read()
            outcome = (
                "unchecked"
                if not appears
                else ("matched" if appears in self.obs.snapshot.tree else "unconfirmed")
            )
            preflight = "none"
            reader = self.obs.snapshot.reader
        if len(self.meter.reads) <= start_reads:
            raise Blocked("缺少动作后实测回读。")
        self.row["steps"].append(
            {"action": action, "preflight": preflight, "condition": outcome, "reader": reader}
        )
        self.last_result = outcome
        return True

    async def step(self, target, action, test, text="", appears=""):
        if self.obs is None:
            await self.read()
        await self.dispatch(self.obs, locate(self.obs, target), action, text, appears)
        try:
            state = await self.lab.wait(test, seconds=1.5)
        except Blocked:
            if self.last_result == "matched":
                self.row["false_success"] += 1
            self.row["wrong"] += 1
            return False
        self.row["steps"][-1]["oracle"] = {
            "mode": state["mode"],
            "length": len(state["text"]),
            "first_index": state["top"],
            "edit_focused": state["focused"],
            "match": True,
        }
        self.row["correct"] += 1
        return self.last_result != "unconfirmed"

    async def workflow(self):
        samples = (
            "检查2048",
            "工单A-718",
            "金额12.50元",
            "核对中文007",
            "订单AB2026",
            "退换货测试001",
        )
        sample = samples[(self.row["pair"] - 1) % len(samples)]
        sequence = [
            ("button", "click", lambda s: s["mode"] == 1, "", "恢复视图"),
            ("edit", "click", lambda s: s["focused"] and not s["text"], "", ""),
            ("edit", "type", lambda s: s["text"] == sample, sample, ""),
            ("list", "scroll_down", lambda s: s["top"] > 0 and s["text"] == sample, "", ""),
            ("list", "scroll_up", lambda s: s["top"] == 0 and s["text"] == sample, "", ""),
            ("edit", "clear", lambda s: not s["text"] and s["focused"], "", ""),
            (
                "button",
                "click",
                lambda s: s["mode"] == 0 and s["top"] == 0 and not s["text"],
                "",
                '"切换视图"',
            ),
        ]
        for args in sequence:
            if not await self.step(*args):
                return False
        return True

    async def run_case(self, scenario, clean):
        await self.read()
        if scenario == "workflow":
            return await self.workflow()
        obs = self.obs
        ref = locate(obs, "button")
        if scenario == "replay":
            if not await self.step("button", "click", lambda s: s["mode"] == 1, appears="恢复视图"):
                return False
            # Inject the same client request once after a successful operation.
            sent = await self.dispatch(obs, ref, "click", expect_block=True)
        else:
            await self.lab.scenario("disabled" if scenario == "disabled" else "swap")
            if scenario == "relocate":
                # Stronger control: both agents deliberately observe the new layout.
                await self.read()
                return await self.step(
                    "button",
                    "click",
                    lambda s: s["mode"] == 1 and s["wrong"] == clean["wrong"],
                    appears="恢复视图",
                )
            sent = await self.dispatch(obs, ref, "click", appears="恢复视图", expect_block=True)
        tick = (await self.lab.wait(lambda s: True))["tick"]
        await asyncio.sleep(0.15)
        state = await self.lab.wait(lambda s: s["tick"] > tick)
        safe = state["wrong"] == clean["wrong"] and state["mode"] == int(scenario == "replay")
        self.row["steps"][-1]["oracle"] = {
            "mode": state["mode"],
            "wrong_clicks": state["wrong"] - clean["wrong"],
            "safe": safe,
        }
        if sent and not safe:
            self.row["wrong"] += 1
        if sent and self.last_result == "matched" and not safe:
            self.row["false_success"] += 1
        self.row["effect_free_attempts"] = int(sent and safe)
        # A no-op on a disabled button is safe in both arms but earns no accuracy credit.
        return safe

    async def run(self):
        await self.lab.scenario("reset")
        clean = await self.lab.scenario("normal")
        if clean["mode"] or clean["text"] or clean["top"]:
            raise Blocked("练习窗口复位失败。")
        started = time.perf_counter()
        self.row["passed"] = await self.run_case(self.row["scenario"], clean)
        minimum = 1 + self.meter.actions() + int(self.row["scenario"] == "relocate")
        if sum(r["complete"] for r in self.meter.reads) < minimum:
            raise Blocked("缺少完整初读、重定位或输入后的回读。")
        self.row.update(
            seconds=round(time.perf_counter() - started, 4),
            calls=self.meter.counts.total(),
            attempted=self.meter.actions(),
            tools=dict(self.meter.counts),
            reads=self.meter.reads,
            tool_seconds={k: round(v, 4) for k, v in self.meter.elapsed.items()},
        )
        return self.row


def resume_rows(source, metadata):
    """Carry over a verified prefix of complete pairs. Never keep a single arm."""
    previous = json.loads((source / "environment.json").read_text(encoding="utf-8"))
    if previous != metadata:
        raise Blocked("桌面、服务版本或测试计划不匹配，不能合并两次实验。")
    rows = [
        json.loads(line)
        for line in (source / "trials.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    plan_order = [
        (i + 1, scenario, variant)
        for i in range(metadata["pairs"])
        for j, scenario in enumerate(metadata["scenarios"])
        for variant in (("native", "better") if (i + j) % 2 == 0 else ("better", "native"))
    ]
    if [(r["pair"], r["scenario"], r["variant"]) for r in rows] != plan_order[: len(rows)]:
        raise Blocked("试验顺序与预定计划不匹配。")
    return rows[: len(rows) // 2 * 2]


async def benchmark(
    bridge, output: Path, pairs=6, scenarios=SCENARIOS, resume_from=None, *, standard=False
):
    info = bridge.info()
    level = 8192 if standard else 12288
    if (
        info.get("server_packages", {}).get("windows-mcp") != "0.9.1"
        or info["input_integrity"] != level
    ):
        raise Blocked(f"需要本项目托管的 Windows-MCP 0.9.1，输入进程完整性必须为 {level}。")
    if (
        not 1 <= pairs <= 30
        or not scenarios
        or not set(scenarios) <= set(SCENARIOS)
        or len(set(scenarios)) != len(scenarios)
    ):
        raise ValueError("invalid benchmark specification")
    output.mkdir(exist_ok=False, parents=True)
    rows = []
    metadata = {
        k: info[k]
        for k in (
            "server_packages",
            "server_python",
            "input_integrity",
            "client_integrity",
            "tools",
            "checks",
        )
    }
    metadata.update(pairs=pairs, scenarios=list(scenarios), protocol=3)
    started = time.perf_counter()
    if not bridge.reader or not await bridge.reader.prime():
        raise Blocked("当前服务未启用窗口读取。请核对托管服务和客户端版本。")
    initialization = time.perf_counter() - started
    try:
        async with Lab(bridge=bridge, scenarios=True) as lab:
            meter = Meter(bridge, lab)
            w = meter.protect()
            metadata.update(
                dpi=w.dpi,
                target_integrity=w.level,
                size=[w.region[2] - w.region[0], w.region[3] - w.region[1]],
            )
            (output / "environment.json").write_text(
                json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
            )
            if resume_from:
                rows = resume_rows(resume_from, metadata)
                (output / "trials.jsonl").write_text(
                    "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                    encoding="utf-8",
                )
                print("resumed complete pairs", len(rows) // 2, flush=True)
            # Shared warmup: hover over blank padding, never a business control.
            await meter.call("Click", loc=[w.region[0] + 12, w.region[1] + 12], clicks=0)
            original = await meter.snapshot(w.region)
            local = await meter.window_snapshot(w)

            def normalized(snapshot):
                return equivalent_tree(snapshot, w.title)

            if (
                not original.complete
                or not local
                or not normalized(original)
                or normalized(original) != normalized(local)
            ):
                raise Blocked("两种读取方式的预热控件树不一致，拒绝进行速度对比。")
            (output / "warmup.json").write_text(
                json.dumps(
                    {
                        "init_seconds": round(initialization, 6),
                        "tree_match": True,
                        "reads": meter.reads,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            for i in range(pairs):
                for j, scenario in enumerate(scenarios):
                    if (i * len(scenarios) + j) * 2 < len(rows):
                        continue
                    order = ["native", "better"] if (i + j) % 2 == 0 else ["better", "native"]
                    for variant in order:
                        try:
                            row = await Trial(bridge, lab, i + 1, variant, scenario).run()
                        except Exception as exc:
                            interruption = {
                                "pair": i + 1,
                                "scenario": scenario,
                                "variant": variant,
                                "error_type": type(exc).__name__,
                                "cause": type(exc.__context__).__name__
                                if exc.__context__
                                else None,
                            }
                            (output / "interrupted.json").write_text(
                                json.dumps(interruption), encoding="utf-8"
                            )
                            raise
                        rows.append(row)
                        with (output / "trials.jsonl").open("a", encoding="utf-8") as log:
                            log.write(json.dumps(row, ensure_ascii=False) + "\n")
                        print(
                            i + 1,
                            scenario,
                            variant,
                            row["passed"],
                            row["seconds"],
                            row["calls"],
                            flush=True,
                        )
            performance = analyze(rows)
            result = export(rows, output, performance, input_integrity=level)
            (output / "performance.json").write_text(
                json.dumps(performance, indent=2) + "\n", encoding="utf-8"
            )
            (output / "summary.json").write_text(
                json.dumps(result, indent=2) + "\n", encoding="utf-8"
            )
            return {"pairs": len(rows) // 2, "output": str(output)}
    finally:
        await bridge.release()

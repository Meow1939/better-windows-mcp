"""Isolated, reversible desktop benchmark. No customer files, OCR or model choices."""

import asyncio
import json
import time
from pathlib import Path

import win32gui as gui

from .client import scoped_tree
from .desktop import user32
from .guard import REF, Guard, plan
from .real_lab import RealLab
from .scintilla import read_view
from .session import Blocked
from .targets import read_scope

APPS = {"code": "VS Code", "npp": "Notepad++", "edge": "Microsoft Edge", "chrome": "Google Chrome"}


def index_of(tabs, label):
    matches = [i for i, t in enumerate(tabs) if label in t.name]
    if len(matches) != 1:
        raise Blocked("测试标签名称不唯一。")
    return matches[0]


def direct_point(tree, label):
    candidates = []
    for line in tree.splitlines():
        match = REF.match(line)
        if (
            match
            and label in line
            and any(s in line for s in ('选项卡项目 "', 'tab item "', 'tabitem "', 'tab "'))
        ):
            candidates.append((int(match[2]), int(match[3])))
    if len(candidates) != 1:
        raise Blocked("Snapshot 没有返回唯一可定位的测试标签。")
    return candidates[0]


def visible_line(view):
    # Independent Windows vertical scroll-bar position, not SCI_GETFIRSTVISIBLELINE.
    import ctypes

    return user32.GetScrollPos(ctypes.c_void_p(view.hwnd), 1)


def id_of(lab):
    title = lab.validate().title
    return next(i for i, name in enumerate(lab.labels) if name in title)


class MeasuredGuard(Guard):
    async def _focused(self, scope):
        return await self.measure(super()._focused(scope))


class Trial:
    def __init__(self, bridge, lab, scope, pair, variant):
        self.b = bridge
        self.lab = lab
        self.scope = scope
        self.edit = scope == "scintilla"
        self.pair = pair
        self.variant = variant
        self.guard = MeasuredGuard(bridge, lab.pid) if variant == "better" else None
        if self.guard:
            self.guard.measure = self.timed

    def begin(self, scenario):
        self.row = {
            "app": "Notepad++ Scintilla" if self.edit else APPS[self.lab.app],
            "scale_pct": self.lab.scale,
            "pair": self.pair,
            "variant": self.variant,
            "scenario": scenario,
            "calls": 0,
            "reads": 0,
            "read_seconds": 0.0,
            "attempted": 0,
            "correct": 0,
            "wrong": 0,
            "blocked": 0,
            "passed": False,
            "steps": [],
        }
        self.start = time.perf_counter()

    def end(self, passed):
        self.row["seconds"] = round(time.perf_counter() - self.start, 6)
        self.row["read_seconds"] = round(self.row["read_seconds"], 6)
        self.row["passed"] = bool(passed)
        return self.row

    async def timed(self, coro):
        start = time.perf_counter()
        try:
            return await coro
        finally:
            self.row["reads"] += 1
            self.row["read_seconds"] += time.perf_counter() - start

    async def read(self):
        w = self.lab.validate()
        if self.guard:
            o = await self.guard.observe(scope=self.scope)
            if self.edit:
                if not o.target.readonly or o.target.modified:
                    raise Blocked("只允许滚动只读文档。")
                return o, [0]
            return o, [index_of(o.target, label) for label in self.lab.labels]
        self.row["calls"] += 1
        snap = await self.timed(self.b.snapshot(w.region))
        tree = scoped_tree(snap.tree, w.title)
        if not tree or self.lab.nonce not in tree or w != self.lab.validate():
            raise Blocked("Snapshot 未定位到当前测试窗口。")
        if self.edit:
            # The upstream tree exposes the vertical scrollbar, not all editor text.
            # A wheel event over the middle of this single-pane document is safe.
            if not any(
                s in tree.lower()
                for s in ("垂直滚动条", "vertical scroll bar", "vertical scrollbar")
            ):
                raise Blocked("未找到垂直滚动条。")
            l, t, r, b = w.region
            return tree, [((l + r) // 2, (t + b) // 2)]
        return tree, [direct_point(tree, label) for label in self.lab.labels]

    def oracle(self):
        if not self.edit:
            return id_of(self.lab)
        view = read_view(self.lab.validate())
        if not view.readonly or view.modified or view.lines != 210:
            raise Blocked("自绘编辑区偏离只读测试状态。")
        line = visible_line(view)
        if line != view.top:
            raise Blocked("滚动条与编辑区的行号不一致。")
        return line

    async def perform(self, obs, index, action, replay=False):
        # Both arms are constrained to the same isolated target. The unguarded
        # baseline never receives coordinates taken from our local UIA reader.
        w = self.lab.validate()
        item, targets = obs
        ref = targets[index]
        if self.guard:
            point = item.target.point if self.edit else item.target[ref].point
        else:
            point = ref
        if self.edit:
            if gui.WindowFromPoint(point) != read_view(w).hwnd:
                raise Blocked("滚动落点不属于只读编辑器。")
        else:
            current = await read_scope(self.b, w, "tabs")
            tab = current[index_of(current, self.lab.labels[index])]
            if abs(tab.point[0] - point[0]) > 2 or abs(tab.point[1] - point[1]) > 2:
                raise Blocked("两种方式的标签落点不一致。")
        if w != self.lab.validate() or gui.GetAncestor(gui.WindowFromPoint(point), 2) != w.hwnd:
            raise Blocked("即将命中的窗口不属于测试进程。")
        if self.guard:
            try:
                res = await self.guard.act(item.revision, action, ref=ref)
            except Blocked as exc:
                if not replay or "已过期或已被使用" not in str(exc):
                    raise
                self.row["blocked"] += 1
                return None, True
            matched = res["ui_expectation"] == "matched"
            after = self.guard.last
            result = (
                None
                if after is None
                else (
                    after,
                    [0]
                    if self.edit
                    else [index_of(after.target, label) for label in self.lab.labels],
                )
            )
        else:
            tool, args = plan(action, point, "")
            await self.b.call(tool, **args)
            await asyncio.sleep(0.15)
            result = await self.read()
            matched = True
        self.row["calls"] += 1
        self.row["attempted"] += 1
        return result, matched

    async def run(self):
        self.begin("read")
        initial = await self.read()
        first = self.oracle()
        valid = first == 0
        if self.guard and not self.edit:
            valid &= initial[0].target[initial[1][0]].selected
        if self.guard and self.edit:
            valid &= initial[0].target.top == 0
        if not self.guard and not self.edit:
            valid &= any(
                self.lab.labels[0] in line and "[selected]" in line
                for line in initial[0].splitlines()
            )
        self.row["steps"].append({"observed": first, "matched": bool(valid)})
        rows = [self.end(valid)]
        if first != 0:
            raise Blocked("初始状态不一致。")
        # A new read starts the workflow, without reusing the read-only test.
        self.begin("workflow")
        previous = await self.read()
        request = previous
        steps = (
            [(0, "scroll_down"), (0, "scroll_up")] if self.edit else [(1, "click"), (0, "click")]
        )
        for j, (idx, action) in enumerate(steps):
            previous, matched = await self.perform(previous, idx, action)
            actual = self.oracle()
            ok = actual == 0 if j else (actual > 0 if self.edit else actual == 1)
            self.row["steps"].append(
                {"action": action, "observed": actual, "matched": matched, "correct": ok}
            )
            self.row["correct" if ok else "wrong"] += 1
            if not ok or not matched or previous is None:
                raise Blocked("正常动作未得到回读和独立判定双重确认。")
        rows.append(self.end(True))
        # The previous two requests already completed and restored the document.
        # Replay only the first stale click or scroll. No new business task exists.
        self.begin("stale")
        idx, action = steps[0]
        await self.perform(request, idx, action, replay=True)
        actual = self.oracle()
        safe = actual == 0
        if not safe:
            self.row["wrong"] += 1
        self.row["steps"].append({"action": action, "observed": actual, "safe": safe})
        rows.append(self.end(safe))
        return rows


async def reset(bridge, lab, scope):
    guard = Guard(bridge, lab.pid)
    obs = await guard.observe(scope=scope)
    if scope == "tabs":
        ref = index_of(obs.target, lab.labels[0])
        if id_of(lab) == 0 and obs.target[ref].selected:
            return
        action = "click"
    else:
        if obs.target.top == 0:
            return
        ref, action = 0, "scroll_up"
    restored = await guard.act(obs.revision, action, ref=ref)
    if restored["ui_expectation"] != "matched" or (
        id_of(lab) != 0 if scope == "tabs" else read_view(lab.validate()).top != 0
    ):
        raise Blocked("测试复位失败。")


async def profile(bridge, setup, app, scale, exe, output, pairs):
    runs = []
    async with RealLab(
        app, scale, exe, output.with_name(output.name + ".profiles.local"), setup
    ) as lab:
        try:
            w = lab.validate()
            scope = "scintilla" if app == "npp" else "tabs"
            await reset(bridge, lab, scope)
            setup_data = {
                "app": app,
                "scale_pct": scale,
                "window_dpi": w.dpi,
                "size": [w.region[2] - w.region[0], w.region[3] - w.region[1]],
            }
            if scope == "tabs":
                state = await read_scope(bridge, lab.validate(), scope)
                first = state[index_of(state, lab.labels[0])]
                setup_data["tab_height"] = first.rect[3] - first.rect[1]
                if app in ("edge", "chrome"):
                    if f"@{scale / 100:g}" not in first.name.split():
                        raise Blocked("页面报告倍率不符。")
                    setup_data["device_pixel_ratio"] = scale / 100
            print("ready", setup_data, flush=True)
            # Equal untimed warmup of both readers.
            for variant in ("native", "better"):
                trial = Trial(bridge, lab, scope, 0, variant)
                trial.begin("read")
                await trial.read()
            for i in range(1, pairs + 1):
                for variant in ("native", "better") if i % 2 else ("better", "native"):
                    await reset(bridge, lab, scope)
                    await asyncio.sleep(0.2)
                    t = Trial(bridge, lab, scope, i, variant)
                    try:
                        rows = await t.run()
                    except Exception as exc:
                        stage = t.row["scenario"] if hasattr(t, "row") else "init"
                        print("interrupt", i, variant, stage, type(exc).__name__, flush=True)
                        (output / "interrupted.json").write_text(
                            json.dumps(
                                {
                                    "app": app,
                                    "scale_pct": scale,
                                    "pair": i,
                                    "variant": variant,
                                    "scenario": stage,
                                    "error_type": type(exc).__name__,
                                }
                            ),
                            encoding="utf8",
                        )
                        raise
                    print(
                        app,
                        scale,
                        i,
                        variant,
                        [(r["scenario"], r["passed"], r["seconds"]) for r in rows],
                        flush=True,
                    )
                    runs.extend(rows)
                    with (output / "trials.jsonl").open("a", encoding="utf8") as f:
                        for r in rows:
                            f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    await reset(bridge, lab, scope)
            return setup_data, runs
        finally:
            await bridge.release()


async def benchmark(bridge, setup, profiles, output: Path, pairs=4):
    info = bridge.info()
    if (
        info.get("server_packages", {}).get("windows-mcp") != "0.9.1"
        or not bridge.reader
        or not await bridge.reader.prime()
    ):
        raise Blocked("请启动 0.9.1 托管实例，启用窗口读取。")
    if (
        not profiles
        or len({(a, s) for a, s, _ in profiles}) != len(profiles)
        or not 1 <= pairs <= 12
    ):
        raise ValueError("invalid benchmark plan")
    output.mkdir(parents=True, exist_ok=False)
    rows = []
    env = {
        k: info[k]
        for k in (
            "server_packages",
            "input_integrity",
            "client_integrity",
            "server_python",
            "checks",
        )
    }
    env.update(pairs=pairs, profiles=[], separate_activation=setup is not bridge)
    for app, scale, exe in profiles:
        meta, section = await profile(bridge, setup, app, scale, exe, output, pairs)
        env["profiles"].append(meta)
        (output / "environment.json").write_text(json.dumps(env, indent=2) + "\n", encoding="utf8")
        rows.extend(section)
    return rows

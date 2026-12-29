"""A reproducible, reversible end-to-end test against an independent state oracle."""

import json
import time
from pathlib import Path

from .guard import REF, Guard
from .lab import Lab
from .session import Blocked


def nearby_ref(obs, point):
    for label, x, y in REF.findall(obs.snapshot.tree):
        if abs(int(x) - point[0]) < 5 and abs(int(y) - point[1]) < 12:
            return int(label)
    return None


async def exercise(bridge, output: Path | None):
    if output:
        output.mkdir(parents=True, exist_ok=False)
    report = {"steps": [], "business_completed": None}
    started = time.monotonic()
    async with Lab(bridge=bridge) as lab:
        guard = Guard(bridge, lab.proc.pid)
        original = lab.initial
        sample = "检查2048"

        async def read(filename=None):
            obs = guard.last
            if obs is None or (filename and not obs.snapshot.image):
                obs = await guard.observe(vision=bool(filename))
            if obs.window.hwnd != lab.hwnd or lab.tag not in obs.snapshot.tree:
                raise Blocked("无法在区域控件树中确认练习窗口的随机标识。")
            if list(obs.window.region) != original["region"]:
                raise Blocked("练习窗口已移动。")
            if output and filename:
                (output / filename).write_bytes(obs.snapshot.image)
            return obs

        async def step(name, action, target, condition, text="", appears="", filename=None):
            obs = await read()
            point = original[target]
            ref = nearby_ref(obs, point)
            pixel = None
            if ref is None:
                if not obs.snapshot.image:
                    obs = await guard.observe(vision=True)
                    if (
                        lab.tag not in obs.snapshot.tree
                        or list(obs.window.region) != original["region"]
                    ):
                        raise Blocked("练习窗口已变化，无法使用像素坐标。")
                left, top, right, bottom = obs.window.region
                w, h = obs.snapshot.size
                pixel = [
                    (point[0] - left) * w // (right - left),
                    (point[1] - top) * h // (bottom - top),
                ]
            result = await guard.act(
                obs.revision,
                action,
                ref=ref,
                pixel=pixel,
                text=text,
                appears=appears,
                after_vision=bool(filename),
            )
            state = await lab.wait(condition)
            if filename:
                await read(filename)
            report["steps"].append(
                {
                    "step": name,
                    "call": result["tool"],
                    "preflight": result["preflight"],
                    "target": "uia" if ref is not None else "pixel",
                    "ui_expectation": result["ui_expectation"],
                    "oracle_match": True,
                    "mode": state["mode"],
                    "first_index": state["top"],
                    "length": len(state["text"]),
                }
            )

        try:
            obs = await read("01-before.png")
            report.update(
                region_size=list(obs.snapshot.size), dpi=obs.window.dpi, random_title_matched=True
            )
            await step("switch", "click", "button", lambda s: s["mode"] == 1, appears="恢复视图")
            await step("focus", "click", "edit", lambda s: s["focused"] and s["text"] == "")
            await step("type", "type", "edit", lambda s: s["text"] == sample, text=sample)
            await step(
                "scroll_down",
                "scroll_down",
                "list",
                lambda s: s["top"] > original["top"],
                filename="02-typed-scrolled.png",
            )
            await step("scroll_up", "scroll_up", "list", lambda s: s["top"] == original["top"])
            if not (await lab.wait(lambda s: s["text"] == sample))["focused"]:
                await step(
                    "refocus", "click", "edit", lambda s: s["focused"] and s["text"] == sample
                )
            await step("clear", "clear", "edit", lambda s: s["text"] == "")
            await step(
                "restore",
                "click",
                "button",
                lambda s: s["mode"] == 0 and s["top"] == original["top"] and not s["text"],
                filename="03-restored.png",
            )
            report["restored"] = True
        finally:
            await bridge.release()
    report["seconds"] = round(time.monotonic() - started, 2)
    if output:
        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report

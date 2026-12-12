"""No-participation retest: badge recognition + safe exit.

GPT-6 裁决 2026-12-11（批准切换华为执行设备，修复 ADB 门禁）
后的三轮不参加复测，华为 Mate 20 Pro 实机，临时台账，绝不参加：
  Round 1: 正常福袋徽章识别（进房 → 身份核实 → 开面板 → 判定 → 退出）。
  Round 2: 购物车遮挡处理（进房 → 错名核实 → 主动点开购物车 →
    安全关掉 → 确认回房内 → 再开面板）。
  Round 3: 退出异常处理（进房 → 退出，页面暂时无法读取时不谎报
    退出，最终确认退出或明确停止）。

执行设备由 --serial / --device-profile 决定（默认华为 Mate 20 Pro，
GPT-6 2026-12-11 批准切换，红米不再作为验收前提）。profile 参数
不在本对话修改——沿用独立 profile 对话确认的配置。

Usage: .venv-rapidocr/bin/python retest_entry_identity.py [--out DIR]
       [--serial 127.0.0.1:15559] [--device-profile mate20pro]
Exit 0 only when all three rounds pass their own bar; otherwise 1.
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from douyin_fudai_runner import (
    DEVICE_PROFILES,
    Adb,
    RapidOcr,
    Runner,
    TesseractOcr,
    check_eligible,
    device_state,
    validate_device_profile,
)
from statistics_core import Observation

ADB = "/home/hatch/workspace/android-emulator/sdk/platform-tools/adb"
# GPT-6 裁决 2026-12-11：执行设备改华为 Mate 20 Pro（用户 2026-12-11
# 09:32 定红米准备淘汰）。红米 127.0.0.1:15560 不再作为验收前提。
DEFAULT_SERIAL = "127.0.0.1:15559"
DEFAULT_PROFILE = "mate20pro"
ROOM = "彩虹夫妇"
WRONG_NAME = "刘媛媛"


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _shot(runner: Runner, out: Path, name: str) -> str:
    png, _ = runner.shot_text()
    path = out / f"{name}.png"
    path.write_bytes(png)
    return str(path)


def _round_entry_panel(
    runner: Runner, out: Path, tag: str, log: list[str],
) -> dict:
    """One entry -> identity -> panel -> judge -> exit round.

    Physical state (is the phone in the room?), page state and
    identity state are recorded separately (GPT-6 裁决 2026-12-10):
    19:00 复测的 retest-result.json 只写 entered:false，但截图证明
    手机在目标房内——三者混在一起就看不出漏判。
    """
    result: dict = {"round": tag, "entered": False, "panel_open": False}
    t0 = time.time()
    if not runner.enter_room(ROOM):
        # Save the physical state as evidence even when the program
        # did not confirm entry (the 19:00 miss: phone was in the
        # room, the program said LOADING).
        _shot(runner, out, f"{tag}-after-failure")
        log.append(f"{_now()} [{tag}] 进房失败（未进入或身份核实未通过）")
        result["error"] = "enter_room returned False"
        result["entry_state"] = runner.last_entry_state
        result["page_state"] = runner.last_page_state
        result["identity_status"] = runner.last_identity_status
        result["identity_actual"] = runner.last_identity_actual
        result["entry_checks"] = list(runner.last_entry_checks)
        return result
    result["entered"] = True
    result["entry_state"] = runner.last_entry_state
    result["page_state"] = runner.last_page_state
    result["identity_status"] = runner.last_identity_status
    result["identity_actual"] = runner.last_identity_actual
    result["entry_checks"] = list(runner.last_entry_checks)
    log.append(f"{_now()} [{tag}] 进房成功（身份已核实）")
    _shot(runner, out, f"{tag}-in-room")
    panel_text = runner.open_bag_panel(ROOM)
    if panel_text is None:
        log.append(f"{_now()} [{tag}] 未找到福袋面板")
        result["error"] = "no bag panel"
        result["exited"] = runner.leave_room()
        result["exit_state"] = runner.last_exit_state
        return result
    result["panel_open"] = True
    _shot(runner, out, f"{tag}-panel")
    obs = Observation(
        room=ROOM, observed_at=datetime.now(), ocr_text=panel_text,
    )
    assessment = check_eligible(obs)
    result["decision"] = str(assessment.decision)
    result["reasons"] = list(assessment.reasons)
    log.append(
        f"{_now()} [{tag}] 面板已开，判定 {assessment.decision}，"
        f"理由 {assessment.reasons}"
    )
    left = runner.leave_room()
    result["exited"] = left
    result["exit_state"] = runner.last_exit_state
    log.append(f"{_now()} [{tag}] 退出回列表：{left}（{runner.last_exit_state}）")
    result["seconds"] = round(time.time() - t0, 1)
    return result


def _round_cart_overlay(
    runner: Runner, out: Path, tag: str, log: list[str],
) -> dict:
    """Round 2 (GPT-6 2026-12-11): cart-overlay handling.

    Enter the room, keep the wrong-room gate proof (one top-band
    read with a wrong name — non-destructive), deliberately open
    the cart, close it safely, verify the room is back, then open
    the bag panel (the badge must be re-found after the overlay
    closes). If the cart never opens, the overlay scenario was not
    produced — reported honestly, no coverage claimed for it.
    """
    result: dict = {"round": tag, "entered": False, "panel_open": False}
    t0 = time.time()
    if not runner.enter_room(ROOM):
        log.append(f"{_now()} [{tag}] 进房失败")
        result["error"] = "enter_room returned False"
        result["entry_state"] = runner.last_entry_state
        result["page_state"] = runner.last_page_state
        result["identity_status"] = runner.last_identity_status
        result["entry_checks"] = list(runner.last_entry_checks)
        return result
    result["entered"] = True
    result["entry_state"] = runner.last_entry_state
    result["identity_status"] = runner.last_identity_status
    _shot(runner, out, f"{tag}-in-room")
    # Wrong-room gate proof (kept from the 17:47 ruling): a wrong
    # name must never match the room we entered.
    status, actual = runner._verify_room_identity(WRONG_NAME)
    result["wrong_name_status"] = status
    result["wrong_name_actual"] = actual
    log.append(
        f"{_now()} [{tag}] 错名核实（{WRONG_NAME}）：{status}，实际：{actual}"
    )
    if status == "match":
        result["error"] = "wrong-name identity matched (entered wrong room)"
        runner.leave_room()
        return result
    # Deliberately open the cart, then close it safely.
    cart = runner.device_profile["cart_tap"]
    if not runner.dry_run:
        runner.adb.tap(*cart)
    time.sleep(3.0)
    page = runner._classify_page()
    result["cart_opened"] = page not in ("room", "coupon", "list")
    log.append(
        f"{_now()} [{tag}] 点开购物车后页面：{page}，"
        f"遮挡层{'已出现' if result['cart_opened'] else '未出现'}"
    )
    closed = runner._close_cart_panel(ROOM)
    result["cart_closed"] = closed
    log.append(f"{_now()} [{tag}] 购物车关闭：{closed}")
    if not closed:
        result["error"] = "cart close unconfirmed (room not back)"
        runner.leave_room()
        return result
    panel_text = runner.open_bag_panel(ROOM)
    if panel_text is None:
        log.append(f"{_now()} [{tag}] 关购物车后未找到福袋面板")
        result["error"] = "no bag panel after cart close"
        result["exited"] = runner.leave_room()
        result["exit_state"] = runner.last_exit_state
        return result
    result["panel_open"] = True
    _shot(runner, out, f"{tag}-panel")
    result["exited"] = runner.leave_room()
    result["exit_state"] = runner.last_exit_state
    log.append(f"{_now()} [{tag}] 面板已开，退出：{result['exited']}")
    result["seconds"] = round(time.time() - t0, 1)
    return result


def _round_exit_exception(
    runner: Runner, out: Path, tag: str, log: list[str],
) -> dict:
    """Round 3 (GPT-6 2026-12-11): exit-exception handling.

    Enter the room, then leave it and record the exit state. The
    pass bar is that the exit is handled correctly: EXIT_VERIFIED
    (normal exit, no exception observed — reported honestly, no
    coverage claimed for the exception path) or EXIT_UNKNOWN /
    EXIT_FAILED with an explicit stop and NO false success. A
    return value that disagrees with the recorded state is a
    failure.
    """
    result: dict = {"round": tag, "entered": False}
    t0 = time.time()
    if not runner.enter_room(ROOM):
        log.append(f"{_now()} [{tag}] 进房失败")
        result["error"] = "enter_room returned False"
        return result
    result["entered"] = True
    _shot(runner, out, f"{tag}-in-room")
    exited = runner.leave_room()
    result["exited"] = exited
    result["exit_state"] = runner.last_exit_state
    result["exception_observed"] = runner.last_exit_state in (
        "EXIT_UNKNOWN", "EXIT_FAILED",
    )
    result["handled_correctly"] = (
        exited == (runner.last_exit_state == "EXIT_VERIFIED")
    )
    log.append(
        f"{_now()} [{tag}] 退出：{exited}（{runner.last_exit_state}），"
        f"异常{'已出现' if result['exception_observed'] else '未出现'}，"
        f"处理{'正确' if result['handled_correctly'] else '错误'}"
    )
    if not result["handled_correctly"]:
        result["error"] = "exit return disagrees with exit_state"
    result["seconds"] = round(time.time() - t0, 1)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="shots/retest-entry-identity")
    parser.add_argument("--serial", default=DEFAULT_SERIAL)
    parser.add_argument("--device-profile", default=DEFAULT_PROFILE)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    log: list[str] = []
    results: list[dict] = []

    # GPT-6 裁决 2026-12-12（启动前配置完整性检查）：在启动抖音、
    # 执行任何 ADB 手机操作之前，先验必需字段齐全、类型/格式正确。
    # 2026-12-12 19:00 华为复测就是缺键中途崩溃：mate20pro 缺
    # live_list_avatar_x 等三个进房键，enter_room() 进房阶段才发现。
    # 预检要在碰手机之前就拦住；缺键不得回退到其他设备配置。
    profile = DEVICE_PROFILES.get(args.device_profile)
    if profile is None:
        log.append(f"未知设备配置 {args.device_profile!r}，停止")
        (out / "retest-log.txt").write_text("\n".join(log), encoding="utf-8")
        return 1
    profile_errors = validate_device_profile(profile, args.device_profile)
    if profile_errors:
        for profile_error in profile_errors:
            log.append(profile_error)
        log.append("配置预检未通过，停止，不启动抖音、不执行任何手机操作")
        (out / "retest-log.txt").write_text("\n".join(log), encoding="utf-8")
        return 1

    # GPT-6 裁决 2026-12-11（修复 ADB 门禁）：逐行解析 adb devices，
    # 精确匹配目标 serial、状态严格等于 device 才放行；不存在、
    # offline、unauthorized、输出为空一律 fail closed，门禁失败后
    # 绝不执行 launch_douyin 或任何手机操作。2026-12-11 19:20 的
    # 崩溃就是子串判断的受害者——华为那行的 "device" 让 offline
    # 的红米被误放行。启动前输出本轮目标设备身份和在线状态。
    adb = Adb(adb_path=ADB, serial=args.serial)
    devices = adb.devices()
    log.append(f"{_now()} 目标设备 {args.serial}（{args.device_profile}）")
    log.append(f"{_now()} 设备：{devices}")
    state = device_state(devices, args.serial)
    log.append(f"{_now()} 目标设备状态：{state or '不存在'}")
    if state != "device":
        log.append(
            f"目标设备 {args.serial} 不在线（{state or '不存在'}），停止，"
            "不启动抖音、不执行任何手机操作"
        )
        (out / "retest-log.txt").write_text("\n".join(log), encoding="utf-8")
        return 1
    try:
        ocr = RapidOcr()
    except RuntimeError:
        ocr = TesseractOcr()
    runner = Runner(
        adb=adb,
        ocr=ocr,
        ledger_path=out / "test-ledger.md",
        log=lambda msg: log.append(f"{_now()} {msg}"),
        device_profile=profile,
    )
    adb.launch_douyin()
    time.sleep(2.0)

    # GPT-6 2026-12-11 acceptance rounds: r1 normal badge
    # recognition, r2 cart-overlay handling, r3 exit-exception
    # handling. A round that fails stops the script (no partial
    # credit); a scenario that never occurs is reported honestly
    # (no coverage claimed for it) rather than faked.
    round_fns = (
        ("r1", _round_entry_panel),
        ("r2", _round_cart_overlay),
        ("r3", _round_exit_exception),
    )
    for tag, fn in round_fns:
        if not runner.ensure_live_list():
            log.append(f"{_now()} [{tag}] 不在直播列表页，停止")
            results.append({"round": tag, "error": "not on live list"})
            break
        _shot(runner, out, f"{tag}-list")
        results.append(fn(runner, out, tag, log))
        if results[-1].get("error"):
            break

    ok = (
        len(results) == 3
        and all("error" not in r for r in results)
        and all(r.get("entered") for r in results)
        and results[0].get("panel_open")
        and results[1].get("panel_open")
        and results[1].get("cart_closed")
        and results[2].get("handled_correctly")
    )
    (out / "retest-result.json").write_text(
        json.dumps({"ok": ok, "rounds": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out / "retest-log.txt").write_text("\n".join(log), encoding="utf-8")
    print("\n".join(log))
    print("OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

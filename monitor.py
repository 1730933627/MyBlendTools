import bpy
import threading
import time
import json
import asyncio
import os
import sys
import platform

# =========================================================
# 全局状态
# =========================================================
STATE = {
    "running": False,
    "mode": "HTTP",

    "engine": "",
    "frame_current": 0,
    "frame_start": 0,
    "frame_end": 0,
    "frame_total": 0,
    "frame_progress": 0.0,
    "frame_time_sec": 0.0,
    "eta_str": "",
    "eta_seconds": 0.0
}

server_thread = None
ws_loop = None
frame_start_time = 0.0

# =========================================================
# 工具函数
# =========================================================
def format_eta(sec):
    if sec <= 0:
        return "N/A"
    days = int(sec // 86400)
    hours = int((sec % 86400) // 3600)
    minutes = int((sec % 3600) // 60)
    seconds = int(sec % 60)

    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0 or days > 0:
        parts.append(f"{hours}h")
    if minutes > 0 or hours > 0 or days > 0:
        parts.append(f"{minutes}m")
    parts.append(f"{seconds}s")
    return " ".join(parts)

def format_time(sec):
    if sec <= 0:
        return "00:00:00"
    m = int(sec // 60)
    s = int(sec % 60)
    return f"00:{m:02d}:{s:02d}"

def shutdown_system():
    sys_plat = platform.system()
    try:
        if sys_plat == "Windows":
            os.system("shutdown /s /t 5")
        elif sys_plat == "Linux":
            os.system("shutdown -h now")
        elif sys_plat == "Darwin":
            os.system("osascript -e 'tell app \"System Events\" to shut down'")
        return True, "关机指令已下发"
    except Exception as e:
        return False, f"关机失败：{str(e)}"

# =========================================================
# 渲染计时
# =========================================================
def on_render_frame_start(scene):
    global frame_start_time
    frame_start_time = time.time()

def on_render_frame_end(scene):
    if not STATE["running"]:
        return

    frame_time = time.time() - frame_start_time

    engine = scene.render.engine
    if engine == "CYCLES":
        engine_name = "CYCLES"
    elif engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        engine_name = "EEVEE"
    else:
        engine_name = engine

    frame_current = scene.frame_current
    frame_start = scene.frame_start
    frame_end = scene.frame_end
    total_frames = frame_end - frame_start + 1
    progress = ((frame_current - frame_start + 1) / total_frames * 100) if total_frames > 0 else 0
    remaining = max(0, frame_end - frame_current)
    eta_sec = frame_time * remaining
    eta_str = format_eta(eta_sec)

    # 控制台输出
    print("渲染引擎：", engine_name)
    print("当前帧：", frame_current)
    print("帧范围：", frame_start, "/", frame_end)
    print("进度：{:.2f}%".format(progress))
    print("当前帧耗时：", format_time(frame_time))
    print("预计剩余时间（ETA）：", eta_str)
    print("-" * 40)

    # 更新状态（全部保留2位小数）
    STATE["engine"] = engine_name
    STATE["frame_current"] = frame_current
    STATE["frame_start"] = frame_start
    STATE["frame_end"] = frame_end
    STATE["frame_total"] = total_frames
    STATE["frame_progress"] = round(progress, 2)
    STATE["frame_time_sec"] = round(frame_time, 2)
    STATE["eta_str"] = eta_str
    STATE["eta_seconds"] = round(eta_sec, 2)

def on_render_complete(scene):
    if not STATE["running"]:
        return
    props = scene.render_monitor

    # 保存开关为True才执行保存
    if props.auto_save_after_render:
        try:
            if bpy.data.filepath:
                bpy.ops.wm.save_mainfile()
                print("[渲染结束] 已自动保存工程")
            else:
                print("[渲染结束] 文件未保存过，跳过保存")
        except Exception as e:
            print(f"自动保存异常: {e}")
    else:
        print("[渲染结束] 自动保存已关闭，跳过保存")

    # 关机开关为True才执行关机
    if props.auto_shutdown_after_render:
        print("[渲染结束] 准备关机")
        ok, msg = shutdown_system()
        print(msg)
    else:
        print("[渲染结束] 自动关机已关闭，不执行关机")

# =========================================================
# HTTP / WebSocket
# =========================================================
def run_http():
    try:
        from flask import Flask, jsonify
        app = Flask(__name__)
        @app.route("/")
        def index():
            return jsonify(STATE)
        app.run(host="127.0.0.1", port=8765, debug=False, use_reloader=False)
    except:
        pass

async def ws_handler(websocket):
    while STATE["running"]:
        try:
            await websocket.send(json.dumps(STATE))
            await asyncio.sleep(0.5)
        except:
            break

async def ws_main():
    import websockets
    async with websockets.serve(ws_handler, "127.0.0.1", 8765):
        while STATE["running"]:
            await asyncio.sleep(1)

def run_ws():
    try:
        import websockets
        global ws_loop
        ws_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(ws_loop)
        ws_loop.run_until_complete(ws_main())
    except:
        pass

# =========================================================
# 启动 / 停止
# =========================================================
def start():
    if STATE["running"]:
        return
    STATE["running"] = True

    if on_render_frame_start not in bpy.app.handlers.render_pre:
        bpy.app.handlers.render_pre.append(on_render_frame_start)
    if on_render_frame_end not in bpy.app.handlers.render_post:
        bpy.app.handlers.render_post.append(on_render_frame_end)
    if on_render_complete not in bpy.app.handlers.render_complete:
        bpy.app.handlers.render_complete.append(on_render_complete)
    global server_thread
    if STATE["mode"] == "HTTP":
        server_thread = threading.Thread(target=run_http, daemon=True)
    else:
        server_thread = threading.Thread(target=run_ws, daemon=True)
    server_thread.start()

def stop():
    STATE["running"] = False
    try:
        if on_render_frame_start in bpy.app.handlers.render_pre:
            bpy.app.handlers.render_pre.remove(on_render_frame_start)
        if on_render_frame_end in bpy.app.handlers.render_post:
            bpy.app.handlers.render_post.remove(on_render_frame_end)
        if on_render_complete in bpy.app.handlers.render_complete:
            bpy.app.handlers.render_complete.remove(on_render_complete)
    except:
        pass
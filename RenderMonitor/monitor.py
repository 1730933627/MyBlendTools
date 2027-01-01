"""
渲染监视模块
HTTP / WebSocket 服务，实时推送渲染进度。
"""
import bpy
import threading
import time
import json
import asyncio
import os
import sys
import platform
from bpy.props import BoolProperty, PointerProperty, EnumProperty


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

http_thread = None
server_thread = None
ws_loop = None
frame_start_time = 0.0
ws_connections = set()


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

    print("渲染引擎：", engine_name)
    print("当前帧：", frame_current)
    print("帧范围：", frame_start, "/", frame_end)
    print("进度：{:.2f}%".format(progress))
    print("当前帧耗时：", format_time(frame_time))
    print("预计剩余时间（ETA）：", eta_str)
    print("-" * 40)

    STATE["engine"] = engine_name
    STATE["frame_current"] = frame_current
    STATE["frame_start"] = frame_start
    STATE["frame_end"] = frame_end
    STATE["frame_total"] = total_frames
    STATE["frame_progress"] = round(progress, 2)
    STATE["frame_time_sec"] = round(frame_time, 2)
    STATE["eta_str"] = eta_str
    STATE["eta_seconds"] = round(eta_sec, 2)
    global ws_loop
    if ws_loop is not None and STATE["mode"] == "WS":
        asyncio.run_coroutine_threadsafe(broadcast_state(), ws_loop)


def on_render_complete(scene):
    if not STATE["running"]:
        return
    props = scene.render_monitor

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

        base_dir = os.path.dirname(os.path.abspath(__file__))
        template_path = os.path.join(base_dir, "monitor_template.html")

        @app.route("/")
        def index():
            return jsonify(STATE)

        @app.route("/info")
        def info_page():
            # 读取html模板
            with open(template_path, "r", encoding="utf-8") as f:
                tpl = f.read()

            if STATE["running"]:
                status_tag = '<span class="running-tag">运行中</span>'
            else:
                status_tag = '<span class="stop-tag">已停止</span>'

            engine_text = STATE["engine"] or "未开始渲染"
            progress_val = STATE["frame_progress"]

            html_out = tpl
            html_out = html_out.replace("__STATUS_TAG__", status_tag)
            html_out = html_out.replace("__MODE__", STATE["mode"])
            html_out = html_out.replace("__ENGINE__", engine_text)
            html_out = html_out.replace("__PROGRESS_VAL__", f"{progress_val:.2f}")
            html_out = html_out.replace("__PROGRESS_TEXT__", f"{progress_val:.2f}")
            html_out = html_out.replace("__FRAME_CURRENT__", str(STATE["frame_current"]))
            html_out = html_out.replace("__FRAME_START__", str(STATE["frame_start"]))
            html_out = html_out.replace("__FRAME_END__", str(STATE["frame_end"]))
            html_out = html_out.replace("__FRAME_TOTAL__", str(STATE["frame_total"]))
            html_out = html_out.replace("__FRAME_TIME_SEC__", f"{STATE['frame_time_sec']:.2f}")
            html_out = html_out.replace("__ETA_STR__", STATE["eta_str"])
            html_out = html_out.replace("__ETA_SECONDS__", f"{STATE['eta_seconds']:.1f}")

            return html_out
        # HTTP固定8765，永远启动
        app.run(host="0.0.0.0", port=8765, debug=False, use_reloader=False)
    except Exception as e:
        print(f"[HTTP ERROR] {e}")

async def ws_handler(websocket):
    # 新客户端加入集合
    ws_connections.add(websocket)
    try:
        # 保持连接，不再主动循环发数据；等待服务端事件推送
        await websocket.wait_closed()
    finally:
        # 连接断开移除
        ws_connections.discard(websocket)

async def ws_main():
    import websockets
    ws_connections.clear()
    async with websockets.serve(ws_handler, "0.0.0.0", 8766):
        while STATE["running"]:
            await asyncio.sleep(1)

async def broadcast_state():
    """向所有已连接ws客户端发送当前STATE，帧渲染完成调用"""
    if not ws_connections:
        return
    payload = json.dumps(STATE)
    # 遍历所有连接发送，失败的忽略
    for ws in list(ws_connections):
        try:
            await ws.send(payload)
        except Exception:
            ws_connections.discard(ws)

def run_ws():
    try:
        import websockets
        global ws_loop
        ws_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(ws_loop)
        ws_loop.run_until_complete(ws_main())
    except Exception as e:
        print(f"[WS ERROR] {e}")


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

    # 永远启动HTTP服务8765，提供网页和json接口
    global http_thread, server_thread
    http_thread = threading.Thread(target=run_http, daemon=True)
    http_thread.start()

    # WS模式额外启动websockets服务8766
    if STATE["mode"] == "WS":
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
    ws_connections.clear()


# =========================================================
# 属性组
# =========================================================
class RenderMonitorProps(bpy.types.PropertyGroup):
    mode: EnumProperty(
        name="Mode",
        items=[
            ("HTTP", "HTTP", ""),
            ("WS", "WebSocket", ""),
        ],
        default="HTTP"
    )
    auto_save_after_render: BoolProperty(
        name="渲染完成自动保存",
        default=False,
        description="勾选：渲染全部完成自动保存工程；取消勾选：不保存"
    )
    auto_shutdown_after_render: BoolProperty(
        name="渲染完成自动关机",
        default=False,
        description="勾选：渲染全部完成自动关机；取消勾选：不关机"
    )


# =========================================================
# 运算符
# =========================================================
class RENDERMONITOR_OT_start(bpy.types.Operator):
    bl_idname = "rendermonitor.start"
    bl_label = "Start"

    def execute(self, context):
        STATE["mode"] = context.scene.render_monitor.mode
        start()
        self.report({'INFO'}, f"Render Monitor Started ({STATE['mode']} mode)")
        return {"FINISHED"}


class RENDERMONITOR_OT_stop(bpy.types.Operator):
    bl_idname = "rendermonitor.stop"
    bl_label = "Stop"

    def execute(self, context):
        stop()
        self.report({'INFO'}, "Render Monitor Stopped")
        return {"FINISHED"}


class RENDERMONITOR_OT_InstallDeps(bpy.types.Operator):
    bl_idname = "rendermonitor.install_deps"
    bl_label = "安装依赖"
    bl_description = "自动安装Flask和WebSockets依赖库"

    def execute(self, context):
        from . import download
        msg = download.check_and_install_dependencies()
        self.report({'INFO'}, msg)
        return {'FINISHED'}


# =========================================================
# 面板
# =========================================================
class MMD_PT_RenderMonitorPanel(bpy.types.Panel):
    bl_label = "渲染监视"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "渲染监视"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        props = scene.render_monitor

        layout.label(text=f"启动服务需要安装模块,默认端口8765")

        # 状态灯
        is_running = STATE.get("running", False)
        row = layout.row()
        if is_running:
            row.alert = False
            row.label(text="RUNNING", icon='CHECKMARK')
        else:
            row.alert = True
            row.label(text="STOPPED", icon='X')

        # 模式 + 控制
        layout.prop(props, "mode")
        layout.separator()

        row = layout.row()
        row.operator("rendermonitor.start", icon="PLAY")
        row.operator("rendermonitor.stop", icon="PAUSE")
        layout.separator()

        engine = STATE.get('engine', scene.render.engine)
        layout.label(text=f"渲染引擎：{engine}")

        frame_current = STATE.get('frame_current', scene.frame_current)
        layout.label(text=f"当前帧：{frame_current}")

        frame_start = STATE.get('frame_start', scene.frame_start)
        frame_end = STATE.get('frame_end', scene.frame_end)
        layout.label(text=f"帧范围：{frame_start} / {frame_end}")

        progress = STATE.get("frame_progress", 0.0)
        layout.label(text=f"进度：{progress:.2f}%")

        frame_time = STATE.get("frame_time_sec", 0.0)
        if frame_time > 0:
            layout.label(text=f"当前帧耗时：{format_time(frame_time)}")
        else:
            layout.label(text="当前帧耗时：00:00:00")

        eta_str = STATE.get("eta_str", "N/A")
        layout.label(text=f"预计剩余时间（ETA）：{eta_str}")

        layout.separator()
        layout.label(text="渲染完成后操作设置：")
        layout.prop(props, "auto_save_after_render", toggle=True)
        layout.prop(props, "auto_shutdown_after_render", toggle=True)


# =========================================================
# 注册
# =========================================================
classes = [
    RenderMonitorProps,
    RENDERMONITOR_OT_start,
    RENDERMONITOR_OT_stop,
    RENDERMONITOR_OT_InstallDeps,
    MMD_PT_RenderMonitorPanel,
]


def register():
    from ._registration import register_classes
    register_classes(classes)
    if not hasattr(bpy.types.Scene, 'render_monitor'):
        bpy.types.Scene.render_monitor = PointerProperty(type=RenderMonitorProps)


def unregister():
    from ._registration import remove_scene_property, unregister_classes
    # 停止服务并移除 handler
    stop()
    remove_scene_property('render_monitor')
    unregister_classes(classes)

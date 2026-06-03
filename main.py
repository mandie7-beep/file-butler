"""
文件管家 - 桌面文件自动归类程序
作者：给妈妈写的
功能：监听桌面新文件，按关键词规则自动移动到对应文件夹
运行：双击运行，会在系统托盘显示图标，后台运行
"""

import os
import json
import time
import shutil
import threading
from pathlib import Path

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

try:
    from plyer import notification
    PLYER_OK = True
except ImportError:
    PLYER_OK = False

try:
    import pystray
    from PIL import Image, ImageDraw
    TRAY_OK = True
except ImportError:
    TRAY_OK = False

# ========== 全局状态 ==========
observer = None        # 文件监听器
monitoring = False     # 当前是否正在监听
rules_data = {}        # 从 rules.json 读取的规则
log_file = "move_log.json"  # 操作日志，用于撤销


# ========== 工具函数 ==========

def load_rules():
    """读取 rules.json，加载规则和路径配置"""
    global rules_data
    with open("rules.json", "r", encoding="utf-8") as f:
        rules_data = json.load(f)
    # 自动设置桌面路径
    if not rules_data.get("desktop_path"):
        rules_data["desktop_path"] = str(Path.home() / "Desktop")
        save_rules()
    # 自动设置基础存储路径（文件移动到的根目录）
    if not rules_data.get("base_path"):
        rules_data["base_path"] = str(Path.home() / "Documents")
        save_rules()
    return rules_data


def save_rules():
    """把当前规则写回 rules.json"""
    with open("rules.json", "w", encoding="utf-8") as f:
        json.dump(rules_data, f, ensure_ascii=False, indent=2)


def get_desktop_path():
    return rules_data.get("desktop_path", str(Path.home() / "Desktop"))


def get_base_path():
    return rules_data.get("base_path", str(Path.home() / "Documents"))


def send_notification(title, message):
    """发送系统通知"""
    if PLYER_OK:
        try:
            notification.notify(
                title=title,
                message=message,
                app_name="文件管家",
                timeout=5
            )
        except Exception:
            pass
    # Mac 系统用 osascript 发通知
    if os.name != "nt":
        try:
            safe_msg = message.replace('"', '\\"')
            os.system(
                f'osascript -e \'display notification "{safe_msg}" with title "文件管家"\''
            )
        except Exception:
            pass


def match_rule(filename):
    """根据文件名匹配规则，返回 (target_folder, description) 或 None"""
    name = filename.lower()
    for rule in rules_data.get("rules", []):
        for kw in rule.get("keywords", []):
            if kw.lower() in name:
                base = get_base_path()
                target = os.path.join(base, rule["target_folder"])
                return target, rule.get("description", "")
    return None


def log_move(src, dst):
    """记录一次文件移动操作，方便以后做撤销"""
    logs = []
    if os.path.exists(log_file):
        with open(log_file, "r", encoding="utf-8") as f:
            logs = json.load(f)
    logs.append({
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "src": src,
        "dst": dst
    })
    with open(log_file, "w", encoding="utf-8") as f:
        json.dump(logs[-100:], f, ensure_ascii=False, indent=2)


def move_file(filepath):
    """核心函数：判断文件应该去哪，然后移动它"""
    filename = os.path.basename(filepath)

    # 跳过临时文件、隐藏文件
    if filename.startswith(".") or filename.endswith(".tmp"):
        return
    # 跳过正在写入的文件（大小在变化）
    try:
        size1 = os.path.getsize(filepath)
        time.sleep(1)
        size2 = os.path.getsize(filepath)
        if size1 != size2:
            return  # 文件还在写入，等下次
    except OSError:
        return

    result = match_rule(filename)
    if not result:
        return  # 没有匹配的规则，不动

    target_dir, description = result
    os.makedirs(target_dir, exist_ok=True)
    dst_path = os.path.join(target_dir, filename)

    # 如果目标已存在，加序号避免覆盖
    if os.path.exists(dst_path):
        name, ext = os.path.splitext(filename)
        counter = 1
        while os.path.exists(os.path.join(target_dir, f"{name}_{counter}{ext}")):
            counter += 1
        dst_path = os.path.join(target_dir, f"{name}_{counter}{ext}")

    try:
        shutil.move(filepath, dst_path)
        log_move(filepath, dst_path)
        send_notification(
            "文件已归类",
            f"{filename}\n已移动到：{description or target_dir}"
        )
        print(f"[文件管家] 已移动：{filename} → {target_dir}")
    except Exception as e:
        print(f"[文件管家] 移动失败：{e}")


# ========== 文件监听 ==========

class DesktopHandler(FileSystemEventHandler):
    """监听桌面文件夹，有新文件时触发"""

    def on_created(self, event):
        if event.is_directory:
            return
        # 等 2 秒再处理，确保文件写入完成
        threading.Timer(2.0, move_file, args=(event.src_path,)).start()

    def on_moved(self, event):
        """处理从其他位置移动到桌面的文件"""
        if event.is_directory:
            return
        threading.Timer(2.0, move_file, args=(event.dest_path,)).start()


def start_monitoring():
    """开始监听桌面"""
    global observer, monitoring
    if monitoring:
        return
    desktop = get_desktop_path()
    if not os.path.exists(desktop):
        print(f"[文件管家] 桌面路径不存在：{desktop}")
        return
    observer = Observer()
    observer.schedule(DesktopHandler(), desktop, recursive=False)
    observer.start()
    monitoring = True
    send_notification("文件管家", "已开始监听桌面文件")
    print(f"[文件管家] 开始监听：{desktop}")


def stop_monitoring():
    """停止监听"""
    global observer, monitoring
    if observer:
        observer.stop()
        observer.join()
        observer = None
    monitoring = False
    send_notification("文件管家", "已停止监听")
    print("[文件管家] 已停止监听")


# ========== 系统托盘图标 ==========

def create_icon():
    """画一个简单的托盘图标（紫色文件夹形状）"""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # 画一个简单文件夹形状
    draw.rounded_rectangle([8, 16, 56, 56], radius=6, fill="#534AB7")
    draw.rounded_rectangle([8, 12, 28, 22], radius=3, fill="#7F77DD")
    # 画一个箭头表示"移动"
    draw.line([32, 30, 44, 30], fill="white", width=3)
    draw.polygon([40, 26, 48, 30, 40, 34], fill="white")
    return img


def run_tray():
    """启动系统托盘图标"""
    if not TRAY_OK:
        print("[文件管家] 未安装 pystray/PIL，无法显示托盘图标")
        print("[文件管家] 直接用命令行运行中...")
        start_monitoring()
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            stop_monitoring()
        return

    icon_img = create_icon()

    def on_start(icon, item):
        start_monitoring()

    def on_stop(icon, item):
        stop_monitoring()

    def on_exit(icon, item):
        stop_monitoring()
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem(lambda _: "● 正在监听" if monitoring else "○ 未监听",
                         lambda _: None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("开始监听", on_start),
        pystray.MenuItem("停止监听", on_stop),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出", on_exit),
    )

    icon = pystray.Icon("文件管家", icon_img, "文件管家", menu)
    icon.run()


# ========== 主入口 ==========

if __name__ == "__main__":
    print("=== 文件管家 启动 ===")
    load_rules()
    print(f"桌面路径：{get_desktop_path()}")
    print(f"归档根目录：{get_base_path()}")
    print(f"已加载 {len(rules_data.get('rules', []))} 条规则")
    run_tray()

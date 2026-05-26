import subprocess
import os
import sys
import time
import glob
import platform
import re
import shutil
import socket

# --- 路径设置 ---
# SCRIPT_DIR: .../AgentChat/scripts
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# PROJECT_ROOT: .../AgentChat (项目根目录)
PROJECT_ROOT = os.path.dirname(SCRIPT_DIR)
# BASE_DIR: .../AgentChat/src
BASE_DIR = os.path.join(PROJECT_ROOT, "src")

BACKEND_DIR = os.path.join(BASE_DIR, "backend")
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")
BACKEND_CONFIG = os.path.join(BACKEND_DIR, "agentchat", "config.yaml")

# 系统判断
IS_WINDOWS = platform.system() == 'Windows'

processes = []


def read_config():
    if not os.path.exists(BACKEND_CONFIG):
        return ""

    with open(BACKEND_CONFIG, "r", encoding="utf-8") as f:
        return f.read()


def read_storage_mode(default="minio"):
    content = read_config()
    match = re.search(r'^storage:\s*\n(?P<body>(?:^[ ]{2}.+\n?)*)', content, re.MULTILINE)
    if not match:
        return default

    mode_match = re.search(r'^[ ]{2}mode:\s*["\']?([^"\'\n#]+)', match.group("body"), re.MULTILINE)
    return mode_match.group(1).strip() if mode_match else default


def read_minio_value(key, default=None):
    """Read a simple scalar value from the storage.minio config block."""
    content = read_config()
    match = re.search(
        r'^[ ]{2}minio:\s*\n(?P<body>(?:^[ ]{4}.+\n?)*)',
        content,
        re.MULTILINE,
    )
    if not match:
        return default

    value_match = re.search(
        rf'^[ ]{{4}}{re.escape(key)}:\s*["\']?([^"\'\n#]+)',
        match.group("body"),
        re.MULTILINE,
    )
    return value_match.group(1).strip() if value_match else default


def is_tcp_open(host, port, timeout=1):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def find_minio_executable():
    minio_cmd = shutil.which("minio")
    if minio_cmd:
        return minio_cmd

    home_minio = os.path.expanduser("~/minio")
    if os.path.exists(home_minio):
        return home_minio

    if IS_WINDOWS:
        home_minio_exe = os.path.expanduser("~/minio.exe")
        if os.path.exists(home_minio_exe):
            return home_minio_exe

    return None


def start_minio_if_needed():
    """Start local MinIO before backend when config uses MinIO storage."""
    storage_mode = read_storage_mode("minio")
    if storage_mode != "minio":
        print("ℹ️ 当前 storage.mode 不是 minio，跳过 MinIO 启动。")
        return

    endpoint = read_minio_value("endpoint", "127.0.0.1:9000")
    host, _, port_text = endpoint.partition(":")
    port = int(port_text or "9000")

    if is_tcp_open(host, port):
        print(f"✅ MinIO 已在 {endpoint} 运行。")
        return

    minio_exe = find_minio_executable()
    if not minio_exe:
        print("❌ 未找到 MinIO 可执行文件，请先安装 MinIO 或把 minio 加入 PATH。")
        print("   WSL 示例：wget https://dl.min.io/server/minio/release/linux-amd64/minio -O ~/minio && chmod +x ~/minio")
        sys.exit(1)

    access_key = read_minio_value("access_key_id", "minioadmin")
    secret_key = read_minio_value("access_key_secret", "minioadmin")
    data_dir = os.path.expanduser("~/minio-data")
    os.makedirs(data_dir, exist_ok=True)

    env = os.environ.copy()
    env["MINIO_ROOT_USER"] = access_key
    env["MINIO_ROOT_PASSWORD"] = secret_key

    print(f"🚀 [Step 2] 启动 MinIO ({endpoint})...")
    minio_process = subprocess.Popen(
        [minio_exe, "server", data_dir, "--address", f":{port}", "--console-address", ":9001"],
        env=env,
        shell=False
    )
    processes.append(minio_process)

    for _ in range(20):
        if minio_process.poll() is not None:
            print("❌ MinIO 启动失败。")
            sys.exit(1)
        if is_tcp_open(host, port):
            print(f"✅ MinIO 已启动，控制台地址：http://localhost:9001")
            return
        time.sleep(0.5)

    print("❌ MinIO 启动超时。")
    sys.exit(1)


def install_dependencies():
    """第一步：在根目录查找 requestment.txt 并安装"""
    print(f"📂 项目根目录定位为: {PROJECT_ROOT}")
    print(f"🚀 [Step 1] 正在查找依赖文件...")

    # --- 修改点：现在去 PROJECT_ROOT (根目录) 找文件，而不是 src 下 ---
    # 匹配 requestment.txt, requirements.txt, request.txt 等
    req_files = glob.glob(os.path.join(PROJECT_ROOT, "request*.txt"))

    # 如果找不到 request*，再试一次 requirements.txt (防止名字完全不匹配)
    if not req_files:
        req_files = glob.glob(os.path.join(PROJECT_ROOT, "requirements.txt"))

    if not req_files:
        print(f"⚠️ 警告：在项目根目录 {PROJECT_ROOT} 下未找到 request*.txt 或 requirements.txt")
        print("跳过依赖安装，尝试直接启动服务...")
        return

    req_file = req_files[0]
    print(f"📦 发现依赖文件: {req_file}")
    print("⏳ 正在安装依赖 (pip install)...")

    try:
        # 使用绝对路径安装，不用担心当前在哪里
        subprocess.run([sys.executable, "-m", "pip", "install", "-r", req_file], check=True)
        print("✅ 依赖安装完成！")
    except subprocess.CalledProcessError:
        print("❌ 依赖安装失败，脚本终止。")
        sys.exit(1)


def start_services():
    """启动 MinIO、后端和前端"""
    try:
        start_minio_if_needed()

        # --- 启动后端 ---
        print(f"🚀 [Step 3] 启动后端 (cwd: {BACKEND_DIR})...")
        if not os.path.exists(BACKEND_DIR):
            print(f"❌ 错误：找不到后端目录 {BACKEND_DIR}")
            return

        backend_process = subprocess.Popen(
            ["uvicorn", "agentchat.main:app", "--port", "7860"],
            cwd=BACKEND_DIR,  # 保持在 /src/backend 运行
            shell=False
        )
        processes.append(backend_process)

        time.sleep(2)

        # --- 启动前端 ---
        print(f"🚀 [Step 4] 启动前端 (cwd: {FRONTEND_DIR})...")
        if not os.path.exists(FRONTEND_DIR):
            print(f"❌ 错误：找不到前端目录 {FRONTEND_DIR}")
            return

        npm_cmd = "npm"
        use_shell = False
        if IS_WINDOWS:
            use_shell = True

        frontend_process = subprocess.Popen(
            [npm_cmd, "run", "dev"],
            cwd=FRONTEND_DIR,  # 保持在 /src/frontend 运行
            shell=use_shell
        )
        processes.append(frontend_process)

        print("\n✨ 服务已启动！日志将混合显示在下方。")
        print("🛑 按 Ctrl+C 可停止服务。\n")

        while True:
            time.sleep(1)
            if backend_process.poll() is not None:
                print("⚠️ 后端服务已退出。")
                break
            if frontend_process.poll() is not None:
                print("⚠️ 前端服务已退出。")
                break

    except KeyboardInterrupt:
        print("\n🛑 接收到停止信号...")
    finally:
        cleanup()


def cleanup():
    print("🧹 正在关闭后台服务...")
    for p in processes:
        if p.poll() is None:
            p.terminate()
    print("👋 再见！")


if __name__ == "__main__":
    # 简单检查
    if not os.path.exists(BASE_DIR):
        print(f"❌ 错误：找不到 src 文件夹 {BASE_DIR}")
        sys.exit(1)

    install_dependencies()
    start_services()
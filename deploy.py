"""Đưa web "Nghe Tài Liệu" lên Hugging Face Spaces (miễn phí) chỉ với 1 lệnh.

Cách dùng:  python deploy.py
Cần: tài khoản https://huggingface.co và 1 Access Token quyền "Write"
     (tạo tại https://huggingface.co/settings/tokens).
"""
from __future__ import annotations

import getpass
import os
import re
import sys
from pathlib import Path

try:
    from huggingface_hub import HfApi
except ImportError:
    print("Đang cài thư viện huggingface_hub...")
    os.system(f'"{sys.executable}" -m pip install -q huggingface_hub')
    from huggingface_hub import HfApi

ROOT = Path(__file__).resolve().parent


def ask(prompt: str, default: str = "", secret: bool = False) -> str:
    env = {"Token": "HF_TOKEN", "Tên Space": "SPACE_NAME", "Mật khẩu": "APP_PASSWORD"}
    for k, v in env.items():
        if prompt.startswith(k) and os.environ.get(v):
            return os.environ[v]
    shown = f"{prompt} [{default}]: " if default else f"{prompt}: "
    val = getpass.getpass(shown) if secret else input(shown)
    return (val or default).strip()


def main() -> None:
    print("=" * 60)
    print(" ĐƯA WEB NGHE TÀI LIỆU LÊN HUGGING FACE SPACES (MIỄN PHÍ)")
    print("=" * 60)
    token = ask("Token Hugging Face (quyền Write)", secret=True)
    if not token:
        sys.exit("Chưa nhập token.")
    api = HfApi(token=token)
    try:
        user = api.whoami()["name"]
    except Exception as e:  # noqa: BLE001
        sys.exit(f"Token không hợp lệ: {e}")
    print(f"✔ Đăng nhập Hugging Face: {user}")

    name = ask("Tên Space", "nghe-tai-lieu")
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or "nghe-tai-lieu"
    pw = ask("Mật khẩu vào web (để trống = ai có link cũng dùng được)", secret=True)

    repo_id = f"{user}/{name}"
    api.create_repo(repo_id, repo_type="space", space_sdk="docker", exist_ok=True, private=False)
    print(f"✔ Đã tạo/cập nhật Space: {repo_id}")

    if pw:
        api.add_space_secret(repo_id, "APP_PASSWORD", pw)
        print("✔ Đã đặt mật khẩu bảo vệ")
    else:
        try:
            api.delete_space_secret(repo_id, "APP_PASSWORD")
        except Exception:  # noqa: BLE001
            pass

    # Kho lưu bền vững cho thư viện đồng bộ (Dataset riêng tư, chỉ bạn xem được)
    dataset_id = f"{user}/{name}-data"
    api.create_repo(dataset_id, repo_type="dataset", private=True, exist_ok=True)
    api.add_space_secret(repo_id, "HF_TOKEN", token)
    api.add_space_variable(repo_id, "HF_DATASET", dataset_id)
    api.add_space_variable(repo_id, "WITH_VIENEU", "1")  # máy chủ HF đủ mạnh cho giọng VieNeu
    print(f"✔ Đã tạo kho lưu thư viện riêng tư: {dataset_id}")

    print("\n(Tuỳ chọn) Khoá Azure Speech giúp giọng Hoài My/Nam Minh luôn ổn định khi dịch vụ miễn phí bận.")
    az_key = ask("Khoá Azure Speech (Enter để bỏ qua)", secret=True) if not os.environ.get("AZURE_SPEECH_KEY") \
        else os.environ["AZURE_SPEECH_KEY"]
    if az_key:
        az_region = os.environ.get("AZURE_SPEECH_REGION") or ask("Vùng Azure (region)", "southeastasia")
        api.add_space_secret(repo_id, "AZURE_SPEECH_KEY", az_key)
        api.add_space_variable(repo_id, "AZURE_SPEECH_REGION", az_region)
        print("✔ Đã cấu hình Azure Speech")

    api.upload_folder(
        repo_id=repo_id, repo_type="space", folder_path=str(ROOT),
        allow_patterns=["app/*.py", "static/**", "Dockerfile", "requirements.txt", "README.md", ".dockerignore"],
        ignore_patterns=["**/__pycache__/**"],
        commit_message="Cập nhật Nghe Tài Liệu",
    )
    sub = f"{user}-{name}".lower().replace("_", "-").replace(".", "-")
    print("\n✔ Đã tải mã nguồn lên. Máy chủ đang được dựng (khoảng 3–6 phút lần đầu).")
    print(f"  Theo dõi tiến trình: https://huggingface.co/spaces/{repo_id}")
    print(f"  ĐỊA CHỈ WEB ĐỂ MỞ TRÊN ĐIỆN THOẠI:  https://{sub}.hf.space")


if __name__ == "__main__":
    main()

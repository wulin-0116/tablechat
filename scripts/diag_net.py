"""网络诊断：找出 Connection error 的真正原因。用法：uv run python scripts/diag_net.py"""
import os
import socket

import httpx
from dotenv import load_dotenv

load_dotenv()
base = os.environ.get("LLM_BASE_URL", "")
key = os.environ.get("LLM_API_KEY", "")
proxy = os.environ.get("HTTPS_PROXY") or "http://127.0.0.1:7897"

print("1) .env 读到的地址：", repr(base))
print("   key：", key[:5] + "...", "长度", len(key))
print("   当前代理变量：", {k: v for k, v in os.environ.items() if "proxy" in k.lower()})

host, port = proxy.rsplit("//", 1)[-1].split(":")
try:
    socket.create_connection((host, int(port)), timeout=3).close()
    print(f"2) 代理端口 {host}:{port} 能连上 ✅")
except Exception as e:
    print(f"2) 代理端口 {host}:{port} 连不上 ❌ {e}")

url = base.rstrip("/") + "/models"
headers = {"Authorization": "Bearer " + key}


def chain(e: BaseException) -> str:
    """把异常链全部展开，显示最底层的原因"""
    parts = []
    while e:
        parts.append(f"{type(e).__name__}: {e}")
        e = e.__cause__ or e.__context__
    return "  <-  ".join(parts)[:400]


for label, kw in [("3) 不走代理", {"trust_env": False}), ("4) 走代理  ", {"proxy": proxy})]:
    try:
        r = httpx.get(url, headers=headers, timeout=20, **kw)
        print(f"{label} → HTTP {r.status_code}  {r.text[:150]!r}")
    except Exception as e:
        print(f"{label} → {chain(e)}")
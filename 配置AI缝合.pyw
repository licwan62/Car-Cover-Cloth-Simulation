"""Set up the OpenAI credential without putting it in shell history."""
import json
import os
import tkinter as tk
from tkinter import ttk
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen
import webbrowser

from scripts.illustrator.sewing_credentials import save_key


def verify():
    key = entry.get().strip()
    if not key or not key.isascii() or any(not 33 <= ord(c) <= 126 for c in key):
        status.set("请输入有效密钥，检查是否包含空格或换行。")
        return
    button.state(["disabled"])
    status.set("正在检查模型权限…")
    root.update_idletasks()
    try:
        request = Request("https://api.openai.com/v1/models/" + quote(model, safe=""),
                          headers={"Authorization": "Bearer " + key})
        with urlopen(request, timeout=12) as response:
            if json.load(response).get("id") != model:
                raise ValueError()
    except HTTPError as error:
        status.set({401: "密钥无效或已失效，请重新粘贴。",
                    403: "无模型查询权限，请检查密钥权限。",
                    404: "此项目无法访问所选模型，请检查模型和权限。"}.get(
                        error.code, f"验证失败（HTTP {error.code}），请稍后重试。"))
    except (OSError, ValueError, AttributeError):
        status.set("未能验证，请检查网络后重试。")
    else:
        try:
            save_key(key)
        except OSError:
            status.set("无法保存密钥，请检查 Windows 账户权限。")
        else:
            entry.delete(0, "end")
            entry.state(["disabled"])
            button.configure(text="完成", command=root.destroy)
            root.unbind("<Return>")
            status.set("已验证并加密保存。打开 optimize_svg.py 即可使用。")
    finally:
        button.state(["!disabled"])


if __name__ == "__main__":
    model = os.getenv("OPENAI_SEWING_MODEL") or "gpt-5.4"
    root = tk.Tk()
    root.title("车罩裁片 · OpenAI 设置")
    root.resizable(False, False)
    root.option_add("*Font", ("Microsoft YaHei UI", 10))
    frame = ttk.Frame(root, padding=22)
    frame.pack()
    ttk.Label(frame, text="配置 AI 缝合", font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")
    ttk.Label(frame, text=f"模型   {model}     ·     仅验证模型访问权限，不上传裁片").pack(anchor="w", pady=(5,18))
    ttk.Label(frame, text="OpenAI API 密钥").pack(anchor="w")
    entry = ttk.Entry(frame, show="●", width=55, exportselection=False)
    entry.pack(fill="x", pady=6)
    ttk.Label(frame, text="使用当前 Windows 账户加密保存，供本机裁片脚本读取。").pack(anchor="w")
    status = tk.StringVar()
    ttk.Label(frame, textvariable=status, foreground="#105681").pack(anchor="w", pady=12)
    ttk.Button(frame, text="打开密钥管理页", command=lambda: webbrowser.open(
        "https://platform.openai.com/api-keys")).pack(side="left")
    button = ttk.Button(frame, text="验证并保存", command=verify)
    button.pack(side="right")
    root.bind("<Return>", lambda event: verify())
    root.bind("<Escape>", lambda event: root.destroy())
    entry.focus_set()
    root.eval("tk::PlaceWindow . center")
    root.lift()
    root.mainloop()

"""One-shot, local-only simulated text for fictional phone numbers."""
import sys
import tkinter as tk


def show():
    data = sys.stdin.buffer.read(10).decode("ascii")
    if len(data) != 10 or not data.isdigit():
        return
    window = tk.Tk()
    window.title("潮汐模拟盘 · 本机测试短信")
    window.configure(bg="#ffffff")
    window.resizable(False, False)
    window.attributes("-topmost", True)
    window.geometry(f"+{max(0,(window.winfo_screenwidth()-380)//2)}+{max(0,(window.winfo_screenheight()-270)//2)}")
    def label(text, size, color):
        tk.Label(window, text=text, fg=color, bg="white", font=("Microsoft YaHei UI",size)).pack(padx=34,pady=7)
    label("虚拟号码尾号 " + data[:4], 13, "#182442")
    label(data[4:], 30, "#315efb")
    label("验证码 5 分钟有效，仅供本机课堂演示", 10, "#53607c")
    tk.Button(window, text="关闭", width=14, command=window.destroy).pack(pady=15)
    window.after(60000, window.destroy)
    window.update()
    sys.stdout.buffer.write(b"ready\n")
    sys.stdout.buffer.flush()
    window.mainloop()


if __name__ == "__main__":
    show()

"""Windows desktop interface for the randomized three-cubes search."""

from __future__ import annotations

import datetime as dt
import json
import multiprocessing as mp
import os
from pathlib import Path
import secrets
import time
import tkinter as tk
from tkinter import messagebox, ttk

from cube_core import TARGETS, SearchConfig, drain_messages, result_digit_limit, search_worker, validate_config


RESULTS_FILE = Path(os.environ.get("CUBE_SEARCH_RESULT_PATH", Path(__file__).with_name("发现的解.jsonl")))
BG = "#f2f5f3"
CARD = "#ffffff"
INK = "#1d302b"
MUTED = "#667872"
GREEN = "#126f5b"
LIGHT_GREEN = "#e4f3ed"
BORDER = "#dce5e0"
FONT = "Microsoft YaHei UI"


def write_result(path: Path, record: dict) -> None:
    """Write verified solutions only, never progress or intermediate candidates."""
    if int(record["target"]) not in TARGETS:
        raise ValueError("目标数不在固定列表中。")
    if sum(int(record[name]) ** 3 for name in ("x", "y", "z")) != int(record["target"]):
        raise ValueError("保存前的独立验算未通过。")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


class CubeSearchApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("三立方数随机搜索")
        self.root.geometry("1080x780")
        self.root.minsize(920, 670)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.context = mp.get_context("spawn")
        self.processes = []
        self.event = None
        self.messages = None
        self.config = None
        self.worker_stats = {}
        self.worker_errors = []
        self.found_keys = set()
        self.latest_result = ""
        self.start_time = None
        self.all_dead_since = None
        self.closing = False
        self.stopping = False
        self.min_digits = tk.StringVar(value="18")
        self.max_digits = tk.StringVar(value="20")
        self.worker_count = tk.StringVar(value=str(min(4, max(1, (os.cpu_count() or 1) // 2))))
        self.status = tk.StringVar(value="准备就绪")
        self.elapsed = tk.StringVar(value="00:00:00")
        self.checked = tk.StringVar(value="0")
        self.rounds = tk.StringVar(value="0")
        self.rate = tk.StringVar(value="0 / 秒")
        self.current = tk.StringVar(value="尚未开始。候选只在内存中生成。")
        self._build()
        self.reset_digit_table(10 ** int(self.max_digits.get()) - 1)
        self.root.after(250, self.poll)

    def label(self, parent, text="", *, size=10, fg=INK, bg=CARD, weight="normal", **kwargs):
        return tk.Label(parent, text=text, font=(FONT, size, weight), fg=fg, bg=bg, **kwargs)

    def _build(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Search.TEntry", fieldbackground="#f8faf9", bordercolor=BORDER, lightcolor=BORDER,
                        darkcolor=BORDER, foreground=INK, padding=(9, 8), font=(FONT, 10))
        style.configure("Start.TButton", background=GREEN, foreground="white", borderwidth=0,
                        font=(FONT, 11, "bold"), padding=(18, 10))
        style.map("Start.TButton", background=[("active", "#0c5b4a"), ("disabled", "#a2bab0")],
                  foreground=[("disabled", "#eef5f2")])
        style.configure("Quiet.TButton", background="#e9eeeb", foreground=INK, borderwidth=0,
                        font=(FONT, 10), padding=(15, 10))
        style.map("Quiet.TButton", background=[("active", "#d8e7df"), ("disabled", "#f2f4f3")],
                  foreground=[("disabled", "#aab8b2")])
        style.configure("Output.TNotebook", background=CARD, borderwidth=0)
        style.configure("Output.TNotebook.Tab", font=(FONT, 10), padding=(12, 6),
                        background="#edf2ef", foreground=INK)
        style.map("Output.TNotebook.Tab", background=[("selected", LIGHT_GREEN)],
                  foreground=[("selected", GREEN)])
        row_height = round(self.root.winfo_fpixels("20p"))
        style.configure("Digits.Treeview", font=(FONT, 10), rowheight=row_height, foreground=INK)
        style.configure("Digits.Treeview.Heading", font=(FONT, 9, "bold"), foreground=INK)

        outer = tk.Frame(self.root, bg=BG, padx=28, pady=20)
        outer.pack(fill="both", expand=True)
        header = tk.Frame(outer, bg=BG)
        header.pack(fill="x", pady=(0, 16))
        self.label(header, "NUMBER THEORY LAB", size=9, fg=GREEN, bg=BG, weight="bold").pack(anchor="w")
        self.label(header, "三立方数随机搜索", size=22, bg=BG, weight="bold").pack(anchor="w", pady=(1, 2))
        self.label(header, "x³ + y³ + z³ = k    ·    任意精度整数计算", size=10, fg=MUTED, bg=BG).pack(anchor="w")

        body = tk.Frame(outer, bg=BG)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=5, uniform="columns")
        body.columnconfigure(1, weight=6, uniform="columns")
        body.rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground=BORDER, padx=20, pady=17)
        right = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground=BORDER, padx=20, pady=17)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        self.label(left, "搜索设置", size=15, weight="bold").pack(anchor="w")
        self.label(left, "随机生成三个整数，命中任一固定目标时保存。", size=9, fg=MUTED,
                   wraplength=410, justify="left").pack(anchor="w", pady=(3, 14))
        self.label(left, "固定目标", size=10, weight="bold").pack(anchor="w")
        target_box = tk.Frame(left, bg="#f5f8f6", padx=10, pady=10)
        target_box.pack(fill="x", pady=(5, 13))
        self.label(target_box, "114   390   627   633   732   921   975", size=10,
                   bg="#f5f8f6", fg=GREEN, weight="bold", wraplength=380, justify="left").pack(anchor="w")
        self.label(left, "三个整数的位数", size=10, weight="bold").pack(anchor="w")
        digits = tk.Frame(left, bg=CARD)
        digits.pack(fill="x", pady=(5, 3))
        self.min_entry = ttk.Entry(digits, textvariable=self.min_digits, width=8, style="Search.TEntry")
        self.max_entry = ttk.Entry(digits, textvariable=self.max_digits, width=8, style="Search.TEntry")
        self.min_entry.pack(side="left", fill="x", expand=True)
        self.label(digits, "  至  ", fg=MUTED).pack(side="left")
        self.max_entry.pack(side="left", fill="x", expand=True)
        self.label(left, "按绝对值计；x、y 按位数均衡抽样，z 优先抵消立方和。",
                   size=9, fg=MUTED, wraplength=410, justify="left").pack(anchor="w", pady=(2, 12))
        self.label(left, "并行进程", size=10, weight="bold").pack(anchor="w")
        self.worker_entry = ttk.Entry(left, textvariable=self.worker_count, width=9, style="Search.TEntry")
        self.worker_entry.pack(anchor="w", pady=(5, 4))
        self.label(left, f"本机有 {os.cpu_count() or 1} 个逻辑处理器；进程越多，资源占用越高。",
                   size=9, fg=MUTED, wraplength=410, justify="left").pack(anchor="w", pady=(0, 12))

        controls = tk.Frame(left, bg=CARD)
        controls.pack(fill="x", pady=(2, 11))
        self.start_button = ttk.Button(controls, text="开始随机搜索", style="Start.TButton", command=self.start)
        self.start_button.pack(side="left", fill="x", expand=True)
        self.stop_button = ttk.Button(controls, text="停止", style="Quiet.TButton", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=(9, 0))
        info = tk.Frame(left, bg=LIGHT_GREEN, padx=12, pady=10)
        info.pack(fill="x", side="bottom")
        self.label(info, "只保存最终解", size=10, bg=LIGHT_GREEN, fg=GREEN, weight="bold").pack(anchor="w")
        self.label(info, "候选和进度仅在内存中；找到解后自动复验并保存。",
                   size=9, bg=LIGHT_GREEN, fg="#41675c", wraplength=400, justify="left").pack(anchor="w", pady=(3, 0))

        result_header = tk.Frame(right, bg=CARD)
        result_header.pack(fill="x")
        self.label(result_header, "运行状态", size=15, weight="bold").pack(side="left")
        self.label(result_header, textvariable=self.status, size=9, fg=GREEN, bg=LIGHT_GREEN,
                   padx=9, pady=4).pack(side="right")
        stats = tk.Frame(right, bg=CARD)
        stats.pack(fill="x", pady=(16, 10))
        for col in range(2):
            stats.columnconfigure(col, weight=1, uniform="stats")
        self.stat_card(stats, 0, 0, "完整求和次数", self.checked)
        self.stat_card(stats, 0, 1, "完整求和速度", self.rate)
        self.stat_card(stats, 1, 0, "随机轮次", self.rounds)
        self.stat_card(stats, 1, 1, "运行时间", self.elapsed)
        self.label(right, textvariable=self.current, size=9, fg=MUTED, wraplength=500,
                   justify="left", anchor="w").pack(fill="x", pady=(0, 12))
        self.output_tabs = ttk.Notebook(right, style="Output.TNotebook")
        self.output_tabs.pack(fill="both", expand=True)
        solutions = tk.Frame(self.output_tabs, bg=CARD, padx=6, pady=6)
        digits_page = tk.Frame(self.output_tabs, bg=CARD, padx=6, pady=6)
        self.output_tabs.add(solutions, text="命中结果")
        self.output_tabs.add(digits_page, text="结果位数统计")
        self.output_tabs.enable_traversal()

        result_footer = tk.Frame(solutions, bg=CARD)
        result_footer.pack(side="bottom", fill="x", pady=(6, 0))
        self.copy_button = ttk.Button(result_footer, text="复制结果", style="Quiet.TButton", padding=(12, 5),
                                      command=self.copy_result, state="disabled")
        self.copy_button.pack(side="right", padx=(8, 0))
        self.label(result_footer, f"结果文件：{RESULTS_FILE}", size=8, fg=MUTED, wraplength=260,
                   justify="left", anchor="w").pack(side="left", fill="x", expand=True)
        result_frame = tk.Frame(solutions, bg="#f7f9f8", highlightthickness=1, highlightbackground=BORDER)
        result_frame.pack(fill="both", expand=True)
        self.result_text = tk.Text(result_frame, height=7, wrap="word", font=(FONT, 10), bg="#f7f9f8",
                                   fg=INK, relief="flat", padx=12, pady=10, cursor="arrow", state="disabled")
        scrollbar = ttk.Scrollbar(result_frame, command=self.result_text.yview)
        self.result_text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.result_text.pack(fill="both", expand=True)
        self.show_text("开始后会在这里显示经过整数精确验算的结果。\n\n"
                       "随机搜索没有覆盖率保证，也无法根据未命中推断无解。")

        self.label(digits_page, "按立方和的绝对值计，0 算 1 位。", size=9, fg=MUTED,
                   anchor="w").pack(fill="x", pady=(0, 6))
        table_frame = tk.Frame(digits_page, bg=CARD)
        table_frame.pack(fill="both", expand=True)
        self.digit_table = ttk.Treeview(table_frame, columns=("digits", "count"), show="headings",
                                        height=6, selectmode="browse", style="Digits.Treeview")
        self.digit_table.heading("digits", text="立方和位数", anchor="w")
        self.digit_table.heading("count", text="次数", anchor="e")
        self.digit_table.column("digits", anchor="w", width=120, minwidth=100)
        self.digit_table.column("count", anchor="e", width=160, minwidth=120)
        digit_scrollbar = ttk.Scrollbar(table_frame, command=self.digit_table.yview)
        digit_scrollbar.pack(side="right", fill="y")
        self.digit_table.configure(yscrollcommand=digit_scrollbar.set)
        self.digit_table.pack(fill="both", expand=True)

        self.label(outer, "流程：同余约束 → 随机生成 → 精确求和 → 筛选三位数 → 比较目标 → 独立复验",
                   size=9, bg=BG, fg=MUTED, anchor="w").pack(fill="x", pady=(12, 0))

    def stat_card(self, parent, row, column, title, variable):
        box = tk.Frame(parent, bg="#f5f8f6", padx=12, pady=10)
        box.grid(row=row, column=column, sticky="nsew", padx=(0 if column == 0 else 5, 5 if column == 0 else 0),
                 pady=(0 if row == 0 else 5, 5 if row == 0 else 0))
        self.label(box, title, size=9, fg=MUTED, bg="#f5f8f6").pack(anchor="w")
        self.label(box, textvariable=variable, size=15, weight="bold", bg="#f5f8f6").pack(anchor="w", pady=(2, 0))

    def show_text(self, text):
        self.result_text.configure(state="normal")
        self.result_text.delete("1.0", "end")
        self.result_text.insert("1.0", text)
        self.result_text.configure(state="disabled")

    def reset_digit_table(self, maximum):
        self.digit_table.delete(*self.digit_table.get_children())
        self.digit_counts = (0,) * result_digit_limit(maximum)
        for digits in range(1, len(self.digit_counts) + 1):
            self.digit_table.insert("", "end", iid=str(digits), values=(f"{digits} 位", "0"))
        self.digit_table.yview_moveto(0)

    def update_digit_table(self):
        histograms = [item["digit_counts"] for item in self.worker_stats.values() if item["digit_counts"]]
        if not histograms:
            return
        counts = tuple(map(sum, zip(*histograms)))
        for digits, (previous, count) in enumerate(zip(self.digit_counts, counts), start=1):
            if previous != count:
                self.digit_table.set(str(digits), "count", f"{count:,}")
        self.digit_counts = counts

    def set_inputs(self, running):
        state = "disabled" if running else "normal"
        for field in (self.min_entry, self.max_entry, self.worker_entry):
            field.configure(state=state)
        self.start_button.configure(state="disabled" if running else "normal")
        self.stop_button.configure(state="normal" if running else "disabled")

    def start(self):
        if self.processes:
            return
        try:
            lo, hi = int(self.min_digits.get()), int(self.max_digits.get())
            workers = int(self.worker_count.get())
            if not 1 <= lo <= hi <= 40:
                raise ValueError("位数范围应满足 1 ≤ 最小位数 ≤ 最大位数 ≤ 40。")
            cpu_count = os.cpu_count() or 1
            if not 1 <= workers <= cpu_count:
                raise ValueError(f"进程数应在 1 到本机逻辑处理器数 {cpu_count} 之间。")
            minimum, maximum = 10 ** (lo - 1), 10**hi - 1
            config = SearchConfig(minimum, maximum, workers, secrets.randbits(64))
            validate_config(config)
        except ValueError as exc:
            messagebox.showerror("无法开始搜索", str(exc), parent=self.root)
            return
        self.config = config
        self.event = self.context.Event()
        self.messages = self.context.Queue()
        self.worker_stats = {}
        self.worker_errors = []
        self.found_keys = set()
        self.latest_result = ""
        self.copy_button.configure(state="disabled")
        self.start_time = time.monotonic()
        self.reset_digit_table(config.maximum)
        self.update_stats()
        self.all_dead_since = None
        self.stopping = False
        self.set_inputs(True)
        self.status.set("正在启动")
        self.current.set("正在生成随机候选；候选和进度只保存在内存中。")
        self.show_text("正在随机搜索。\n\n若有命中，程序会独立复验并将结果保存到本地。")
        try:
            for index in range(workers):
                process = self.context.Process(target=search_worker, args=(config, index, self.event, self.messages))
                process.start()
                self.processes.append(process)
        except Exception as exc:
            self.worker_errors.append(f"无法启动进程：{exc}")
            self.event.set()
            self.stopping = True
            if not self.processes:
                self.finish()

    def stop(self):
        if self.event is not None and self.processes:
            self.event.set()
            self.stopping = True
            self.status.set("正在停止")
            self.stop_button.configure(state="disabled")

    def on_close(self):
        if self.processes:
            self.closing = True
            self.stop()
        else:
            self.root.destroy()

    def copy_result(self):
        if self.latest_result:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.latest_result)

    def accept_solution(self, message):
        if self.config is None:
            return
        target, triple = message["target"], tuple(message["triple"])
        if (target not in TARGETS or len(triple) != 3
                or sum(v**3 for v in triple) != target
                or any(not self.config.minimum <= abs(v) <= self.config.maximum for v in triple)):
            self.worker_errors.append("搜索结果未通过主进程独立验算，已停止。")
            self.event.set()
            return
        key = (target, tuple(sorted(triple)))
        if key in self.found_keys:
            return
        self.found_keys.add(key)
        x, y, z = triple
        record = {
            "time": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "target": str(target), "x": str(x), "y": str(y), "z": str(z),
            "seed": str(self.config.seed),
            "minimum_digits": len(str(self.config.minimum)),
            "maximum_digits": len(str(self.config.maximum)),
            "worker": message["worker"],
        }
        equation = f"{target} = ({x})³ + ({y})³ + ({z})³"
        details = f"{equation}\n\n精确验算：{x**3 + y**3 + z**3}"
        try:
            write_result(RESULTS_FILE, record)
            details += f"\n\n已保存到：\n{RESULTS_FILE}"
        except Exception as exc:
            details += f"\n\n保存失败：{exc}\n请立即复制上面的结果。"
        if self.latest_result:
            self.latest_result += "\n\n" + details
        else:
            self.latest_result = details
        self.show_text(self.latest_result)
        self.copy_button.configure(state="normal")
        self.status.set("发现解，正在停止" if self.event.is_set() else "发现解，继续搜索")

    def poll(self):
        if self.processes and self.messages is not None:
            for message in drain_messages(self.messages):
                kind = message.get("type")
                if kind in ("progress", "done"):
                    self.worker_stats[message["worker"]] = message
                elif kind == "found":
                    self.accept_solution(message)
                elif kind == "error":
                    self.worker_errors.append(message.get("error", "工作进程发生未知错误。"))
                    self.event.set()
            self.update_stats()
            if all(not process.is_alive() for process in self.processes):
                # Queue feeder messages may arrive just after the last process exits.
                if self.all_dead_since is None:
                    self.all_dead_since = time.monotonic()
                elif time.monotonic() - self.all_dead_since >= 0.75:
                    self.finish()
            else:
                self.all_dead_since = None
                if not self.stopping and not self.latest_result and not self.worker_errors:
                    self.status.set("搜索中")
        if self.closing and not self.processes:
            self.root.destroy()
            return
        self.root.after(250, self.poll)

    def update_stats(self):
        tested = sum(item["tested"] for item in self.worker_stats.values())
        rounds = sum(item["rounds"] for item in self.worker_stats.values())
        three_digit = sum(item["three_digit"] for item in self.worker_stats.values())
        elapsed = max(0.001, time.monotonic() - self.start_time)
        hours, remainder = divmod(int(elapsed), 3600)
        minutes, seconds = divmod(remainder, 60)
        self.checked.set(f"{tested:,}")
        self.rounds.set(f"{rounds:,}")
        self.rate.set(f"{int(tested / elapsed):,} / 秒")
        self.elapsed.set(f"{hours:02}:{minutes:02}:{seconds:02}")
        self.current.set(f"正三位数结果 {three_digit:,} 次。随机碰撞可能重复，不代表完整覆盖。")
        self.update_digit_table()

    def finish(self):
        for process in self.processes:
            process.join(timeout=0.1)
            if process.exitcode not in (0, None):
                self.worker_errors.append(f"工作进程异常退出，退出码：{process.exitcode}")
        self.processes = []
        if self.messages is not None:
            self.messages.close()
            self.messages = None
        self.event = None
        self.set_inputs(False)
        if self.worker_errors:
            self.status.set("运行出错")
            error_text = "\n\n".join(self.worker_errors)
            self.show_text((self.latest_result + "\n\n" if self.latest_result else "") + error_text)
        elif self.latest_result:
            self.status.set("已发现并验算")
        else:
            self.status.set("已停止")
            self.show_text("搜索已停止，尚未发现解。\n\n随机采样可能重复，未命中并不表示无解。")


def main():
    mp.freeze_support()
    root = tk.Tk()
    CubeSearchApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

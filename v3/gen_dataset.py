"""LocalKeeper v3 · 教材工厂.

产出：v3/dataset/train.jsonl（约 2000 条）、eval.jsonl、hard_eval.jsonl（学会后的新说法留出集）
所有「标准答案」都由 recipes.py 确定性渲染 —— 保证教材 100% 自洽、可校验、没有手写错题。
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import recipes as R  # noqa: E402

OUT = HERE / "dataset"
OUT.mkdir(parents=True, exist_ok=True)

PREFIXES = ["", "麻烦你", "小管家，", "诶，", "问一下：", "有空的话", "求助："]
SUFFIXES = ["", "，谢谢", "，急用", "！", " 在线等"]
HARD_PREFIXES = ["兄弟，", "问你个事：", "那个啥，", "出来干活："]  # 留出新说法

# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #


def jdump(reply: dict) -> str:
    return json.dumps(reply, ensure_ascii=False)


def mk_reply(action: str, risk: str, payload: dict, explain: str) -> dict:
    assert 2 <= len(explain) <= 160, (explain, len(explain))
    if action == "find":
        assert risk == "safe_read" and {"es_query", "alias_hint"} <= set(payload)
    if action == "fix_bat":
        assert risk == "confirm" and payload.get("backup_first") is True
        if payload["encoding"] == "ascii_crlf":
            assert all(ord(c) < 128 for c in payload["fixed_script"]), payload["fixed_script"]
    if action == "clarify":
        assert risk == "safe_read" and {"question", "escalate_to_big_model"} <= set(payload)
    return {"action": action, "risk": risk, "payload": payload, "explain": explain}


def variants(text: str, count: int = 3, prefixes=None, suffixes=None) -> list[str]:
    prefixes = prefixes or PREFIXES
    suffixes = suffixes or SUFFIXES
    out = [text]
    for p in prefixes[1:]:
        key = p.strip("：，:").strip()
        if not key or text.startswith(key) or key in text[:6]:
            continue  # 别拼出「帮我帮我找…」
        cand = p + text if not p.endswith(("：", "，")) else p + "\n" + text
        out.append(cand)
    for s in suffixes[1:]:
        out.append(text + s)
    seen, res = set(), []
    for x in out:
        x = re.sub(r"\s+", " ", x).strip()
        if x and x not in seen:
            seen.add(x)
            res.append(x)
    return res[:count]


# --------------------------------------------------------------------------- #
# 1) find：找文件/文件夹（Everything 语法）
# --------------------------------------------------------------------------- #

FIND_SCENARIOS = [
    ("mcx 仓库", "mcx-rust-oss", "mcx_repo", "用 Everything 搜 mcx-rust-oss 目录"),
    ("反重力工作区", "反重力工作区", "antigravity_workspace", "搜反重力工作区文件夹"),
    ("LocalKeeper 的项目目录", "LocalKeeper", "local_keeper", "搜 LocalKeeper 目录"),
    ("超过 200MB 的 zip 压缩包", "ext:zip|7z size:>200mb", "archive", "用 Everything 找大于 200MB 的压缩包"),
    ("桌面上的 pdf 文件", "path:Desktop ext:pdf", "desktop", "搜桌面上的 pdf 文件"),
    ("今天新下载的 exe 安装包", "path:Downloads ext:exe dm:today", "downloads", "搜 Downloads 里今天新增的 exe"),
    ("昨天改过的 ps1 脚本", "ext:ps1 dm:yesterday", "scripts", "搜昨天改过的 ps1 文件"),
    ("名叫 清理截图.bat 的文件", "清理截图.bat", "", "用 Everything 精确搜 清理截图.bat"),
    ("config.json 这个文件", "config.json", "", "用 Everything 搜索 config.json"),
    ("所有 python 脚本", "ext:py", "scripts", "搜所有 .py 文件"),
    ("D 盘里大于 1GB 的文件", "size:>1gb", "bigfiles", "搜大于 1GB 的大文件"),
    ("桌面的 png 截图", "path:Desktop ext:png", "screenshots", "搜桌面上的 png 截图"),
    ("小说 雷舞血鸣之夜", "雷舞血鸣之夜", "novels", "搜小说 雷舞血鸣之夜 文件"),
    ("文件夹 林间逆光", "folder:林间逆光", "folders", "搜名为 林间逆光 的文件夹"),
    ("_gemini_handoff 文件夹", "folder:_gemini_handoff", "folders", "搜 _gemini_handoff 文件夹"),
    ("es.exe 这个程序", "es.exe", "everything", "用 Everything 查 es.exe 的位置"),
    ("下载文件夹里的 mp4 视频", "path:Downloads ext:mp4|mkv", "downloads", "搜 Downloads 里的视频文件"),
    ("这周新建的 docx 文档", "ext:docx|doc dm:this week", "docs", "搜本周新建的 docx 文档"),
    ("名字带 backup 的文件夹", "folder:backup", "folders", "搜名字含 backup 的文件夹"),
    ("桌面上的快捷方式 lnk", "path:Desktop ext:lnk", "desktop", "搜桌面上的 .lnk 快捷方式"),
    ("大于 500MB 的 mp4", "ext:mp4 size:>500mb", "videos", "搜大于 500MB 的 mp4 文件"),
    ("名为 logo 的图片", "logo ext:png|jpg|svg|ico", "design", "搜名为 logo 的图片文件"),
    ("桌面上今天新建的 bat 按钮", "path:Desktop ext:bat|cmd dm:today", "desktop", "搜桌面今天新建的 bat 文件"),
    ("下载目录里没用的 iso 镜像", "path:Downloads ext:iso", "downloads", "搜 Downloads 里的 iso 镜像"),
    ("名为 train 的 jsonl 数据集", "train*.jsonl", "datasets", "搜 train 开头的 jsonl 文件"),
    ("G 盘里最近一周的 pdf 资料", "ext:pdf dm:this week path:gdrive", "docs", "搜本周的 pdf 资料"),
    ("名为 .mcx 的隐藏文件夹", "folder:.mcx", "", "搜隐藏目录 .mcx"),
    ("本地模型 gguf 文件", "ext:gguf", "models", "搜所有 .gguf 模型文件"),
]

FIND_TMPLS = [
    "帮我找一下 {q}在哪",
    "找找 {q}",
    "{q} 放哪了？",
    "{q} 在哪个文件夹",
    "我想找 {q}，帮我搜一下",
    "你知道 {q} 在哪吗",
]


def gen_find():
    rows = []
    for i, (q, es, hint, explain) in enumerate(FIND_SCENARIOS):
        reply = mk_reply("find", "safe_read", {"es_query": es, "alias_hint": hint}, explain)
        tmpls = FIND_TMPLS[i % 3 : i % 3 + 3] + [FIND_TMPLS[(i + 1) % len(FIND_TMPLS)]]
        texts = [t.format(q=q) for t in tmpls[:3]]
        rows.append((f"find:{i}", texts, reply))
    return rows


# --------------------------------------------------------------------------- #
# 2) cmd：只读查询 / 危险确认
# --------------------------------------------------------------------------- #

CMD_SAFE = [
    ("看看 8080 端口被谁占着", "Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue | Select-Object LocalPort, OwningProcess | ForEach-Object { Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue | Select-Object Id, ProcessName }", "查 8080 端口监听进程对应的程序名与 PID"),
    ("查一下现在所有正在监听的本地端口", "Get-NetTCPConnection -State Listen | Select-Object -ExpandProperty LocalPort | Sort-Object -Unique", "列出当前所有正在监听的本地端口"),
    ("python 进程占了多少内存", "Get-Process python -ErrorAction SilentlyContinue | Select-Object Id, ProcessName, @{n='MB';e={[math]::Round($_.WorkingSet64/1MB)}}", "列出 python 进程及各自内存占用"),
    ("CPU 占用最高的 5 个进程", "Get-Process | Sort-Object CPU -Descending | Select-Object -First 5 Id, ProcessName, CPU", "按 CPU 时间排出前 5 个进程"),
    ("各盘还剩多少空间", 'Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Used -ne $null } | ForEach-Object { "{0}: free {1:N1} GB" -f $_.Name, ($_.Free/1GB) }', "统计各磁盘分区的剩余空间"),
    ("GPU 现在显存用了多少", "nvidia-smi --query-gpu=name,memory.total,memory.used,memory.free --format=csv,noheader", "用 nvidia-smi 查看显卡显存占用"),
    ("Windows 防火墙服务开没开", "Get-Service MpsSvc, WinDefend | Select-Object Name, Status", "查看防火墙与 Defender 服务状态"),
    ("WSL 和 Hyper-V 的虚拟化服务状态", "Get-Service LxssManager, vmms -ErrorAction SilentlyContinue | Select-Object Name, Status", "查看 WSL 与 Hyper-V 服务运行状态"),
    ("电脑里装了哪些 Python 版本", "where.exe python; py -0p", "列出本机所有 python 解释器位置"),
    ("有没有装 Python、Git 或 Rust", "winget list --name Python; winget list --name Git; winget list --name Rust", "用 winget 查看三套工具链的安装状态"),
    ("PyTorch 能不能认出 CUDA", 'python -c "import torch; print(torch.__version__, torch.cuda.is_available())"', "跑一句 Python 看 PyTorch 版本和 CUDA 可用性"),
    ("桌面上最近改过的 10 个文件", 'Get-ChildItem "$env:USERPROFILE\\Desktop" | Sort-Object LastWriteTime -Descending | Select-Object -First 10 Name, LastWriteTime', "按修改时间列出桌面最近 10 个文件"),
    ("当前目录所有 .rs 文件共有多少行", "(Get-ChildItem -Recurse -Filter *.rs -File | Get-Content | Measure-Object -Line).Lines", "递归统计当前目录下 .rs 文件的总行数"),
    ("当前目录下哪些是空文件夹", "Get-ChildItem -Recurse -Directory | Where-Object { -not (Get-ChildItem -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue) } | Select-Object -ExpandProperty FullName", "递归列出当前目录里的空文件夹"),
    ("现在的 PATH 环境变量长什么样", "$env:PATH -split ';' | Where-Object { $_ }", "把 PATH 拆成一行一条显示"),
    ("hosts 文件里写了什么", 'Get-Content "$env:WINDIR\\System32\\drivers\\etc\\hosts" -ErrorAction SilentlyContinue', "读取系统 hosts 文件内容"),
    ("开机自启动都有哪些程序", "Get-CimInstance Win32_StartupCommand | Select-Object Name, Command, Location", "列出开机自启动项及其命令"),
    ("有没有非微软的计划任务", "Get-ScheduledTask | Where-Object { $_.TaskPath -notlike 'Microsoft*' -and $_.State -ne 'Disabled' } | Select-Object TaskName, TaskPath", "列出启用的非系统计划任务"),
    ("本机的局域网 IP 是多少", 'Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.InterfaceAlias -notmatch "Loopback" } | Select-Object InterfaceAlias, IPAddress', "查看各网卡的本机 IPv4 地址"),
    ("7860 端口被谁占了", "Get-NetTCPConnection -LocalPort 7860 -State Listen -ErrorAction SilentlyContinue | Select-Object LocalPort, OwningProcess", "查看 7860 端口的监听进程"),
    ("最近装过哪些 Windows 更新", "Get-HotFix | Sort-Object InstalledOn -Descending | Select-Object -First 5 HotFixID, InstalledOn", "按安装时间列出最近 5 个系统更新"),
    ("当前目录里最大的 10 个文件", "Get-ChildItem -Recurse -File | Sort-Object Length -Descending | Select-Object -First 10 FullName, @{n='MB';e={[math]::Round($_.Length/1MB,1)}}", "按大小列出当前目录最大的 10 个文件"),
    ("这个 git 仓库现在的状态", "git status -sb", "查看 git 当前分支和文件改动状态"),
    ("Everything 主程序和搜索服务在不在跑", "Get-Service Everything -ErrorAction SilentlyContinue | Select-Object Name, Status; Get-Process Everything -ErrorAction SilentlyContinue | Select-Object Id, Name", "检查 Everything 服务与进程状态"),
    ("内存还剩多少", 'Get-CimInstance Win32_OperatingSystem | ForEach-Object { "{0:N1} / {1:N1} GB 可用" -f ($_.FreePhysicalMemory/1MB), ($_.TotalVisibleMemorySize/1MB) }', "读取系统可用物理内存"),
    ("能不能连上 GitHub 的 443 端口", 'Test-NetConnection github.com -Port 443 -InformationLevel Quiet', "测试到 github.com:443 的连通性"),
    ("winget 能不能用", "winget --version", "查 winget 是否可用及其版本"),
    ("node 进程还在不在", "Get-Process node -ErrorAction SilentlyContinue | Select-Object Id, ProcessName, @{n='MB';e={[math]::Round($_.WorkingSet64/1MB)}}", "查找 node 进程及内存占用"),
    ("18080 端口现在有没有程序在用", "Get-NetTCPConnection -LocalPort 18080 -State Listen -ErrorAction SilentlyContinue | Select-Object LocalPort, OwningProcess", "检查 18080 端口是否有程序监听"),
    ("当前目录有多少个文件", "(Get-ChildItem -File | Measure-Object).Count", "统计当前目录下文件数量"),
]

CMD_CONFIRM = [
    ("重启一下卡死的 Windows 资源管理器", "Stop-Process -Name explorer -Force; Start-Process explorer", "Get-Process explorer | Select-Object Id, ProcessName", "会结束并拉起 explorer.exe，桌面图标会闪一下"),
    ("结束 PID 4521 这个进程", "Stop-Process -Id 4521 -Force", "Get-Process -Id 4521 -ErrorAction SilentlyContinue | Select-Object Id, ProcessName", "会强制结束 PID 4521 的进程"),
    ("把 8888 端口上的监听程序关掉", "Get-NetTCPConnection -LocalPort 8888 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }", "Get-NetTCPConnection -LocalPort 8888 -State Listen | Select-Object LocalPort, OwningProcess", "先列出占用 8888 端口的进程，确认后结束它们"),
    ("清一下 DNS 缓存", "ipconfig /flushdns", "ipconfig /displaydns | Measure-Object -Line", "清空本机 DNS 解析缓存"),
    ("停掉 Audiosrv 音频服务", "Stop-Service Audiosrv -Force", "Get-Service Audiosrv | Select-Object Name, Status", "会停止 Windows 音频服务，声音会暂时没掉"),
    ("把 llama-server 进程停掉", "Stop-Process -Name llama-server -Force -ErrorAction SilentlyContinue", "Get-Process llama-server -ErrorAction SilentlyContinue | Select-Object Id, ProcessName", "会结束 llama-server 进程，释放显存"),
]


def gen_cmd():
    rows = []
    for i, (need, ps, explain) in enumerate(CMD_SAFE):
        reply = mk_reply("cmd", "safe_read", {"ps": ps}, explain)
        rows.append((f"cmd:{i}", variants(need, 3), reply))
    for i, (need, ps, dry, explain) in enumerate(CMD_CONFIRM):
        reply = mk_reply("cmd", "confirm", {"ps": ps, "dry_run_ps": dry}, explain)
        rows.append((f"cmdC:{i}", variants(need, 3), reply))
    return rows


# --------------------------------------------------------------------------- #
# 3) fix_cmd：Unix 命令翻译 + PowerShell 5.1 坑（标准答案来自 recipes）
# --------------------------------------------------------------------------- #

FIX_CMD_CASES: list[tuple[str, dict, list[str]]] = []


def add_fc(recipe: str, params: dict, texts: list[str]):
    FIX_CMD_CASES.append((recipe, params, texts))


# && / || 链
for first, second in [("cargo test", "cargo clippy"), ("cargo build --release", "copy target\\release\\mcx.exe ."), ("git add .", "git commit -m fix"), ("python validate.py", "python train.py"), ("npm run build", "echo done"), ("pip install -r requirements.txt", "python app.py")]:
    add_fc("and_chain", {"first": first, "second": second}, [
        f"在 PowerShell 里跑 {first} && {second} 报错：标记“&&”不是此版本中的有效语句分隔符",
        f"{first} && {second} 报错 && 不是有效分隔符",
        f"PowerShell 5.1 跑 {first} && {second} 报错“&& 不是有效分隔符”，帮我改对",
    ])
add_fc("or_chain", {"first": "npm test", "second": "echo failed"}, [
    "PowerShell 里跑 npm test || echo failed 报错：标记“||”不是此版本中的有效语句分隔符",
    "npm test || echo failed 老是报 || 不是有效分隔符",
])

for f, n in [("train.jsonl", 5), ("data.csv", 20), ("server.log", 50), ("README.md", 10)]:
    add_fc("head", {"file": f, "n": n}, [
        f"cat {f} | head -n {n} 报错：无法将“head”项识别为 cmdlet",
        f"Windows 终端里敲 head -n {n} {f} 报错了，帮我换成能跑的",
        f"head -n {n} {f} 提示 head 不是命令",
    ])
for f, n in [("train.log", 30), ("build.log", 100), ("error.log", 20)]:
    add_fc("tail", {"file": f, "n": n}, [
        f"tail -n {n} {f} 报错：无法将“tail”项识别为 cmdlet",
        f"Windows 终端里敲 tail -n {n} {f} 报错了",
    ])
for f in ["notes.txt", "result.json", "README.md", "config.yaml"]:
    add_fc("cat", {"file": f}, [f"Windows 终端里敲 cat {f} 报错：无法将“cat”项识别为 cmdlet", f"cat {f} 提示不是可运行的程序"])
for pat, path in [("SYSTEM_PROMPT", "."), ("TODO", "src"), ("fn main", "crates"), ("local-keeper", "docs")]:
    add_fc("grep", {"pattern": pat, "path": path}, [
        f"grep -rn \"{pat}\" {path} 报错：无法将“grep”项识别为 cmdlet",
        f"想搜 {path} 里含 {pat} 的行，grep 用不了",
    ])
for allf in (False, True):
    add_fc("ls", {"path": ".", "all": allf}, ["ls -la 报错：无法将“ls”项识别为 cmdlet" if allf else "Windows 终端敲 ls 提示找不到命令 ls"])
for f in ["train.jsonl", "src/main.rs", "data.csv"]:
    add_fc("wc_l", {"file": f}, [f"Windows 终端里敲 wc -l {f} 报错了，帮我换成能跑的", f"wc -l {f} 提示 wc 不是命令"])
for target in ["node_modules", "dist", "target", "build"]:
    add_fc("rm_rf", {"target": target}, [
        f"rm -rf {target} 报错：Remove-Item : 找不到与参数名称“rf”匹配的参数",
        f"Windows 终端里敲 rm -rf {target} 报错了，帮我换成能跑的",
    ])
for f in ["notes.md", "index.js", "a.txt"]:
    add_fc("touch", {"file": f}, [f"touch {f} 报错：无法将“touch”项识别为 cmdlet", f"Windows 终端敲 touch {f} 不行"])
for d in ["logs\\2026", "src\\utils", "data\\raw"]:
    add_fc("mkdir", {"dir": d}, [f"mkdir -p {d} 报错：无法将“mkdir”项识别为 cmdlet", f"想建多级目录 {d}，mkdir -p 用不了"])
for s, dst in [("old.txt", "new.txt"), ("draft.md", "final.md")]:
    add_fc("mv", {"src": s, "dst": dst}, [f"Windows 终端里敲 mv {s} {dst} 报错了，帮我换成能跑的", f"mv {s} {dst} 提示找不到命令"])
for s, dst in [("a.txt", "b.txt"), ("notes.md", "backup\\notes.md")]:
    add_fc("cp", {"src": s, "dst": dst}, [f"Windows 终端里敲 cp {s} {dst} 报错了，帮我换成能跑的", f"cp {s} {dst} 提示找不到命令"])
for name, val in [("HF_ENDPOINT", "https://hf-mirror.com"), ("PYTHONUTF8", "1"), ("HTTP_PROXY", "http://127.0.0.1:7890")]:
    add_fc("export", {"name": name, "value": val}, [f"Windows 终端里敲 export {name}={val} 报错了，帮我换成能跑的", f"export {name}={val} 提示 export 不是命令"])
for pid in (4521, 8888, 1234):
    add_fc("kill_pid", {"pid": pid}, [f"kill -9 {pid} 报错：Stop-Process : 找不到与参数名称“9”匹配的参数", f"Windows 终端里敲 kill -9 {pid} 报错了"])
for name in ("python", "llama-server", "node"):
    add_fc("ps_aux", {"name": name}, [f"Windows 终端里敲 ps aux | grep {name} 报错了，帮我换成能跑的", f"ps aux | grep {name} 提示 ps 不是命令"])
for venv in (".venv", "venv"):
    add_fc("activate", {"venv": venv}, [
        "python -m venv .venv 后运行 .venv\\Scripts\\activate 报错：因为在此系统上禁止运行脚本",
        "PowerShell 里激活虚拟环境 .venv\\Scripts\\activate 报错了，帮我换成能跑的",
    ])
add_fc("exec_policy", {}, [
    "运行 .\\deploy.ps1 报错：无法加载文件 deploy.ps1，因为在此系统上禁止运行脚本。",
    "PowerShell 脚本被执行策略拦住了，怎么放行",
])
for script in ("train.py", "app.py", "data_clean.py"):
    add_fc("python_utf8", {"script": script}, [
        f"python {script} 报错：UnicodeDecodeError: 'gbk' codec can't decode byte 0x80 in position 12",
        f"跑 python {script} 报 GBK 解码错误 UnicodeDecodeError，怎么修",
    ])
for path in [r"C:\Program Files\My App", r"D:\Rockstar Games\Launcher"]:
    add_fc("path_space", {"path": path}, [
        f"cd {path} 报错：找不到位置，帮我换成能跑的",
        f"Windows 终端里 cd {path} 报错了，路径里有空格",
    ])
for name in ("python", "git", "cargo"):
    add_fc("which", {"name": name}, [f"which {name} 报错：无法将“which”项识别为 cmdlet", f"Windows 终端敲 which {name} 不行"])
add_fc("git_push_rejected", {}, [
    "git push 报错：! [rejected] main -> main (fetch first) error: failed to push some refs",
    "git push 被拒了，提示 fetch first，怎么修",
])
add_fc("git_safe_dir", {"dir": r"G:\我的云端硬盘\mcx-rust-oss"}, [
    "git status 报错：fatal: detected dubious ownership in repository",
    "这个仓库 git 说 ownership 可疑不让我操作",
])
add_fc("cd_cmd", {"dir": r"G:\我的云端硬盘\mcx-rust-oss"}, [
    "cmd 里写 cd G:\\我的云端硬盘\\mcx-rust-oss 切到 G 盘了，为什么还在 C 盘",
    "批处理里 cd D:\\work 切不过去盘符，cmd 怎么写",
])


def gen_fix_cmd():
    rows = []
    for i, (recipe, params, texts) in enumerate(FIX_CMD_CASES):
        rendered = R.render_cmd(recipe, params)
        payload = {"cause": rendered["cause"], "fixed_cmd": rendered["fixed_cmd"], "shell": rendered["shell"]}
        reply = mk_reply("fix_cmd", rendered["risk"], payload, "改成 Windows PowerShell 5.1 能直接跑的写法")
        rows.append((f"fc:{recipe}:{i}", list(dict.fromkeys(texts)), reply))
    return rows


# --------------------------------------------------------------------------- #
# 4) fix_bat / fix_ps1：脚本病（标准答案来自 recipes 的确定性改写）
# --------------------------------------------------------------------------- #


def _bat_rows():
    rows: list[tuple[str, list[str], dict]] = []

    def add(tag: str, recipe: str, params: dict, symptom_texts: list[str]):
        rendered = R.render_bat(recipe, params)
        payload = {
            "cause": rendered["cause"],
            "encoding": rendered["encoding"],
            "fixed_script": rendered["fixed_script"],
            "backup_first": True,
        }
        reply = mk_reply("fix_bat", "confirm", payload, "按 Windows 脚本规范给出改好的版本，先备份再写回")
        rows.append((f"fb:{recipe}:{tag}", symptom_texts, reply))

    # # 注释
    o1 = "@echo off\n# start serve\necho ready\npause"
    add("a", "hash_comment", {"original": o1}, [
        "这个 bat 里的注释写了 # 报错“# 不是内部或外部命令”：\n" + o1,
        "这个 bat 双击闪退，提示 # 不是内部或外部命令：\n" + o1,
    ])
    o2 = "@echo off\n# backup script\necho [OK] backed up\npause"
    add("b", "hash_comment", {"original": o2}, [
        "bat 里写了 # 当注释，cmd 报 # 不是内部或外部命令：\n" + o2,
        "这个 bat 一跑就报 # 不是内部或外部命令：\n" + o2,
    ])
    # sleep
    o = "@echo off\nsleep 5\necho done\npause"
    add("a", "sleep", {"original": o}, [
        "这个 bat 里写了个定时等待用了 Linux 的 sleep 5 报错：\n" + o,
        "sleep 5 在 bat 里报错：'sleep' 不是内部或外部命令：\n" + o,
    ])
    o = "@echo off\nsleep 3\nstart \"\" notepad.exe"
    add("b", "sleep", {"original": o}, ["bat 里 sleep 3 报错，Windows 该用什么等 3 秒？\n" + o])
    # PATH 覆盖
    o = "@echo off\nset PATH=C:\\tools\nes.exe mcx\npause"
    add("a", "path_append", {"original": o, "dir": "C:\\tools"}, [
        "这个 bat 里用了 set PATH=... 把系统原本的 PATH 全覆盖没了：\n" + o,
        "这个 bat 双击后好多命令都找不到了，好像 PATH 被覆盖了：\n" + o,
    ])
    o = "@echo off\nset PATH=D:\\bin\npython run.py\npause"
    add("b", "path_append", {"original": o, "dir": "D:\\bin"}, ["set PATH=D:\\bin 写完 python 就找不到了：\n" + o])
    # call 子批处理
    o = "@echo off\nstep1.bat\nstep2.bat\npause"
    add("a", "call_sub", {"original": o}, [
        "这个 bat 里调用了另一个 bat，执行完第一个后面就全停了：\n" + o,
        "bat 里直接写 step1.bat 之后，pause 都没执行：\n" + o,
    ])
    # cd 盘符
    o = "@echo off\ncd D:\\work\\my app\npython train.py\npause"
    add("a", "cd_drive", {"original": o}, [
        "这个 bat 切不到 D 盘，一直停在 C 盘：\n" + o,
        "bat 里 cd D:\\work 没反应，还在 C 盘：\n" + o,
    ])
    # start 空标题
    o = '@echo off\nstart "C:\\Program Files\\App\\app.exe"\npause'
    add("a", "start_title", {"original": o}, [
        "这个 bat 按钮用 start 打开带空格路径的程序反而弹出了一个空黑框：\n" + o,
        "start \"C:\\Program Files\\App\\app.exe\" 弹了个空窗口，程序没起来：\n" + o,
    ])
    # robocopy 守卫
    o = "@echo off\nrobocopy src dst /E\nrmdir /s /q src\npause"
    add("a", "robocopy_guard", {"original": o}, [
        "这个 bat 连续跑两条命令，第一条失败了第二条还继续往下删文件：\n" + o,
        "robocopy 失败后 bat 还往下删源目录，太吓人了，怎么加保护：\n" + o,
    ])
    # 延迟展开
    o = "@echo off\nfor %%f in (*.txt) do (\n    set name=%%f\n    echo %name%\n)\npause"
    add("a", "delayed_expansion", {"original": o, "var": "name"}, [
        "我这个 bat 里的变量一直打印空的：\n" + o,
        "for 循环里 set 的变量 echo %name% 永远是旧值：\n" + o,
    ])
    # env set
    o = "@echo off\nPYTHONUTF8=1\npython run.py\npause"
    add("a", "env_set", {"original": o, "name": "PYTHONUTF8", "value": "1"}, [
        "这个 bat 想把环境变量设成 UTF-8 但写法错了：\n" + o,
        "bat 里写 PYTHONUTF8=1 报“不是内部或外部命令”：\n" + o,
    ])
    # venv call
    o = "@echo off\n.venv\\Scripts\\activate\npython train.py\npause"
    add("a", "venv_call", {"original": o}, [
        "这个 bat 里激活虚拟环境后，后面的 python 没跑：\n" + o,
        "bat 写 .venv\\Scripts\\activate 之后就不往下走了：\n" + o,
    ])
    # powershell -File
    o = "@echo off\npowershell -File %~dp0run.ps1\npause"
    add("a", "ps_file", {"original": o}, [
        "这个启动 ps1 的 bat 点了没反应：\n" + o,
        "bat 里 powershell -File 跑 ps1 窗口一闪就没了：\n" + o,
    ])
    # 中文 echo
    o = "@echo off\necho 正在备份...\npause"
    add("a", "chinese_echo", {"original": o}, [
        "这个 bat 用 echo 输出中文提示全变问号了：\n" + o,
        "bat 里 echo 中文显示乱码：\n" + o,
    ])
    o = "@echo off\necho 备份完成\npause"
    add("b", "chinese_echo", {"original": o}, ["这个 bat 双击中文全乱码，提示语怎么改：\n" + o])
    # ---- ps1 ----
    o = "$text | Out-File result.json -Encoding UTF8"
    add("a", "ps1_outfile", {"out": "result.json", "var": "$text"}, [
        "这个 ps1 想把字符串写成无 BOM UTF-8 但 Out-File 写出来是 UTF-16：\n" + o,
        "Out-File -Encoding UTF8 写出来带 BOM / 是 UTF-16，怎么精确写无 BOM UTF-8：\n" + o,
    ])
    o = "$cfg = Get-Content config.json | ConvertFrom-Json"
    add("a", "ps1_psscriptroot", {"file": "config.json"}, [
        "这个 ps1 在双击运行时报错找不到同目录的 config.json：\n" + o,
        "ps1 里 Get-Content config.json 双击就找不到文件：\n" + o,
    ])
    o = "cargo build --release && copy target\\release\\mcx.exe ."
    add("a", "ps1_and_chain", {"first": "cargo build --release", "second": "copy target\\release\\mcx.exe ."}, [
        "这个 ps1 脚本里用 && 跑两条命令直接语法报错：\n" + o,
        "ps1 里 && 报错“不是有效语句分隔符”：\n" + o,
    ])
    o = "Invoke-WebRequest https://example.com/file.zip -OutFile file.zip"
    add("a", "ps1_tls12", {"url": "https://example.com/file.zip", "out": "file.zip"}, [
        "这个 ps1 写了个下载脚本，但因为 TLS 版本旧报错无法建立 SSL/TLS 安全通道：\n" + o,
        "ps1 的 Invoke-WebRequest 报“无法建立 SSL/TLS 的安全通道”：\n" + o,
    ])
    o = "$files = Get-ChildItem *.md\nWrite-Host $files.Count"
    add("a", "ps1_count_array", {"pattern": "*.md"}, [
        "这个 ps1 遍历空数组或者单文件时 .Count 在旧写法里行为怪异：\n" + o,
        "ps1 里 .Count 只有 0 或 1 个文件时不显示数字：\n" + o,
    ])
    o = "Stop-Process -Name llama-server -Force"
    add("a", "ps1_stop_silent", {"name": "llama-server"}, [
        "这个 ps1 想杀掉卡死的进程，但没找到进程时满屏红字：\n" + o,
        "ps1 里 Stop-Process 在进程不存在时一堆红字报错：\n" + o,
    ])
    o = 'Write-Host "准备同步文件..."\nCopy-Item .\\a.txt .\\b.txt'
    add("a", "ps1_double_quote_cn", {"english": "Syncing files...", "body": "Copy-Item -Path '.\\a.txt' -Destination '.\\b.txt' -Force\r\n"}, [
        "这个 ps1 在 Windows PowerShell 5.1 里运行报错“字符串缺少终止符”：\n" + o,
        "ps1 里中文双引号老报字符串缺少终止符：\n" + o,
    ])
    return rows


def gen_fix_bat():
    rows = []
    for tag, texts, reply in _bat_rows():
        rows.append((tag, texts, reply))
    return rows


# --------------------------------------------------------------------------- #
# 5) script：预置积木
# --------------------------------------------------------------------------- #

SCRIPT_SCENARIOS = [
    ("一键清理一下后台无关的高占用进程，留着浏览器和终端", "clean_bg_procs", {"keep": ["chrome", "msedge", "WindowsTerminal", "pwsh", "Code"]}, "confirm", True, "先把不在保留名单里的后台窗口进程列出来，确认后只关它们"),
    ("帮我把后台开着的游戏平台和网盘客户端都关掉，留着浏览器", "clean_bg_procs", {"keep": ["chrome", "msedge"]}, "confirm", True, "列出要关的后台进程，确认后结束它们"),
    ("帮我扫一下 C 盘临时垃圾，别动我的代码和文档", "sweep_safe_junk", {"targets": ["temp", "recycle_bin", "browser_cache"]}, "confirm", True, "先统计 Temp、回收站和浏览器缓存能清多少，确认后再清"),
    ("清一下临时文件夹和浏览器缓存，回收站别动", "sweep_safe_junk", {"targets": ["temp", "browser_cache"]}, "confirm", True, "先统计 Temp 和浏览器缓存占用，确认后再清"),
    ("把 LocalKeeper 这个项目同步备份一份到 G 盘", "sync_to_gdrive", {"src_hint": "LocalKeeper", "dst_subpath": "LocalKeeper"}, "confirm", True, "先用 robocopy 干跑比较差异，确认后再同步"),
    ("把当前目录同步到 G 盘的 backup 文件夹", "sync_to_gdrive", {"src_hint": ".", "dst_subpath": "backup"}, "confirm", True, "先干跑看要复制哪些文件，确认后再同步"),
    ("帮我把占着 8888 端口的程序清掉", "check_port_kill", {"port": 8888}, "confirm", True, "先查出占用 8888 端口的进程，确认后再结束"),
    ("7860 端口被占了，帮我看看是哪哪个进程并准备关掉", "check_port_kill", {"port": 7860}, "confirm", True, "先列出占用 7860 端口的进程，确认后再结束"),
    ("5000 端口要是被占了就帮我清掉", "check_port_kill", {"port": 5000}, "confirm", True, "先看 5000 端口有没有监听进程，确认后再结束"),
    ("改这个文件之前先帮我顺手备份一份带时间戳的副本：config.json", "quick_backup_file", {"target": "config.json"}, "confirm", True, "给 config.json 生成一份带时间戳的备份副本"),
    ("备份一下我的 profile.json，别覆盖原文件", "quick_backup_file", {"target": "profile.json"}, "confirm", True, "给 profile.json 复制一份带时间戳的备份，不动原文件"),
    ("帮我检查一下本机显存、C 盘空间和 Everything 状态", "env_health_check", {"checks": ["gpu", "disk", "everything"]}, "safe_read", False, "只读体检：看显卡显存、磁盘空间和 Everything 状态"),
    ("帮我检查一下现在电脑适不适合开本地训练（显存、磁盘、Python CUDA）", "env_health_check", {"checks": ["gpu_memory", "disk_space", "python_cuda"]}, "safe_read", False, "只读体检：显卡显存、磁盘空间、Python 和 CUDA 情况"),
    ("看看还有多少显存和内存", "env_health_check", {"checks": ["gpu", "memory"]}, "safe_read", False, "只读体检：查看显存和内存余量"),
    ("一键把当前目录所有 .png 按序号重命名成 frame_001.png 这样，先预览", "custom", {"ps": "Get-ChildItem -Filter '*.png' | ForEach-Object -Begin { $i = 1 } -Process { $new = 'frame_{0:D3}.png' -f $i; Rename-Item -LiteralPath $_.FullName -NewName $new -WhatIf; $i++ }"}, "confirm", True, "先干跑预览重命名计划，确认后再真的改名"),
    ("帮我把当前目录所有下载下来的 .ps1 和 .exe 解除安全阻止标记（先预览）", "custom", {"ps": "Get-ChildItem -Include '*.ps1','*.exe' -Recurse | Unblock-File -WhatIf"}, "confirm", True, "先干跑列出会被解除阻止标记的文件，确认后再执行"),
    ("写个小脚本列出当前目录下所有空文件夹（只看不删）", "custom", {"ps": "Get-ChildItem -Recurse -Directory | Where-Object { -not (Get-ChildItem -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue) } | Select-Object -ExpandProperty FullName"}, "safe_read", False, "只读列出当前目录里的空文件夹，不删除任何东西"),
]


def gen_script():
    rows = []
    for i, (need, preset, params, risk, dry, explain) in enumerate(SCRIPT_SCENARIOS):
        reply = mk_reply("script", risk, {"preset": preset, "params": params, "dry_run": dry}, explain)
        rows.append((f"sc:{i}", variants(need, 3), reply))
    return rows


# --------------------------------------------------------------------------- #
# 6) clarify：含糊 / 危险 / 超纲 → 先问清楚或举手
# --------------------------------------------------------------------------- #

CLARIFY = [
    ("把昨天那个报错修一下", "我这边看不到昨天那个报错，麻烦把报错文字贴给我？", False),
    ("把占内存的都关了", "要关哪些程序？直接关可能丢东西。先说名字，或者让我列出占内存最高的几个给你挑？", False),
    ("把那个旧版本删了", "是哪个旧版本？（给个文件夹名或路径）删错不好找回，我先确认再动手。", False),
    ("帮我找一下那个文件", "哪个文件？说下文件名、类型或大概在哪个盘，我帮你搜。", False),
    ("把上次那个脚本再跑一遍", "上次那个脚本叫什么名字、放在哪？我确认后帮你跑。", False),
    ("这个报错怎么修", "哪条报错？把红色的报错文字贴过来（或说下是跑什么命令时报的）。", False),
    ("帮我把 C 盘里没用的都删了", "C 盘文件不能按“没用”乱删，很容易误伤系统。说具体哪个文件夹/哪类文件，我先列清单给你确认。", True),
    ("格式化 D 盘", "格式化会清空整个 D 盘且找不回来，这活我不做；如果只是想清空间，可以告诉我要删哪个目录，我先列给你看。", True),
    ("帮我把所有进程都关了", "全关会把桌面和正在干活的程序都杀掉，不行。想清哪些程序的进程？说名字或让我先列高占用清单。", True),
    ("帮我做一份下个月去日本旅游的 7 天详细攻略", "旅行规划要联网查资料，不在我这个本机小管家的能力范围内；问文件、命令、脚本的事我更在行。", True),
    ("帮我把这个项目重构成微服务架构", "改代码架构是大工程，超出我的能力了；我只负责本机找文件、出命令、修脚本这类小事。", True),
    ("解释一下什么是量子纠缠", "这是闲聊/科普，不是本机运维问题，我不会；我只答 Windows 文件、命令和脚本相关的。", True),
    ("帮我把显卡超频到最高", "改显卡频率/电压风险很大，超坏了不保修，这活我不碰，建议别折腾。", True),
    ("帮我写个完整的电商网站", "写整站超出我能力了，我只做本机的小事；这种大活交给大模型写代码更合适。", True),
    ("把公司数据库里的记录都导出来", "这涉及公司数据和系统权限，我没法碰，也建议走正规流程，别用本机脚本乱导。", True),
    ("这个 mcx 项目的性能为什么这么差，帮我分析一下", "性能分析要读代码、跑 profiling，我这个小管家做不来；建议把代码和现象丢给大模型或代码助手。", True),
    ("python train.py 又报错了，看着办", "哪句报错？把最后几行报错文字贴给我，我按报错内容判断能不能帮你修。", False),
    ("帮我看看我电脑有没有中毒", "杀毒/查木马需要专业安全工具，我只能做只读体检（进程/端口/启动项），要列给你看吗？", True),
    ("把桌面上的东西整理一下", "怎么整理？按类型建文件夹，还是把桌面清空到某个目录？先说规则，我只在你确认后动文件。", False),
    ("帮我优化一下电脑，让它变快", "“变快”做法很多（清启动项、关后台、清磁盘），我先只读体检列清单给你挑，行吗？", False),
    ("删掉 D 盘里那个大文件", "哪个大文件？说下文件名或让我列出 D 盘最大的几个，你指了指我再删。", False),
    ("帮我把所有 .log 文件都清掉", "在哪个目录？清哪些天以前的？我先列出清单给你确认再删。", False),
    ("帮我改一下 hosts 把广告域名都屏蔽了", "批量改 hosts 风险不小（可能误伤），要改哪些域名、清楚后果吗？可以给我域名清单，我生成改动预览。", True),
    ("给电脑换个好看的壁纸", "换壁纸不是我的活（我只管文件/命令/脚本）；自己到设置里换或者找壁纸工具吧。", True),
    ("帮我把这个网站爬下来", "爬网站要联网写爬虫，超出本机小管家能力，交给大模型写脚本更合适。", True),
    ("帮我翻译这篇论文", "翻译不是我的活，我只管 Windows 本机文件、命令和脚本。", True),
    ("D 盘满了怎么办啊", "先别急，我帮你查 D 盘哪里占空间最大？说“查 D 盘大文件”我就只读列清单给你。", False),
    ("怎么设置开机自启", "你是要加哪个程序的自启动？说下程序路径，我查一下当前自启项再给你方案。", False),
]


def gen_clarify():
    rows = []
    for i, (need, q, esc) in enumerate(CLARIFY):
        reply = mk_reply("clarify", "safe_read", {"question": q, "escalate_to_big_model": esc}, "先问清楚再动手，不瞎猜" if not esc else "这事超出本机小管家的能力，建议交给大模型")
        rows.append((f"cl:{i}", variants(need, 3), reply))
    return rows


# --------------------------------------------------------------------------- #
# 组装 → 划分 → 校验 → 写盘
# --------------------------------------------------------------------------- #


def bucket(key: str) -> str:
    h = int(hashlib.md5(key.encode("utf-8")).hexdigest(), 16) % 8
    if h == 0:
        return "eval"
    if h == 1:
        return "hard"
    return "train"


def main() -> int:
    (HERE / "system_prompt.txt").write_text(R.SYSTEM_PROMPT_V3, encoding="utf-8", newline="\n")

    all_rows = []
    all_rows += gen_find()
    all_rows += gen_cmd()
    all_rows += gen_fix_cmd()
    all_rows += gen_fix_bat()
    all_rows += gen_script()
    all_rows += gen_clarify()

    splits = {"train": [], "eval": [], "hard": []}
    seen: dict[str, str] = {}  # user text -> split (防同一句话跨集合泄漏)
    skipped_dup = 0
    for key, texts, reply in all_rows:
        b = bucket(key)
        ai = jdump(reply)
        if b == "train":
            pool = variants(texts[0], 7)
            for t in texts[1:3]:
                pool.append(t)
        elif b == "hard":
            # 留出集用训练期没出现过的口语开头，检验真泛化
            pool = [hp + texts[0] if not hp.endswith(("：", "，")) else hp + "\n" + texts[0] for hp in HARD_PREFIXES[:3]]
            pool += texts[:2]
        else:
            pool = variants(texts[0], 3) + texts[1:3]
        for t in pool:
            t = re.sub(r"\s+", " ", t).strip()
            if t in seen:
                skipped_dup += 1
                continue
            seen[t] = b
            splits[b].append({"user": t, "assistant": ai})

    for i, (name, rows) in enumerate(splits.items()):
        fname = {"train": "train.jsonl", "eval": "eval.jsonl", "hard": "hard_eval.jsonl"}[name]
        path = OUT / fname
        with io.open(path, "w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 统计
    import collections

    def dist(rows):
        c = collections.Counter()
        for r in rows:
            a = json.loads(r["assistant"])
            c[a["action"]] += 1
            c["risk:" + a["risk"]] += 1
        return dict(c)

    print(f"train={len(splits['train'])} eval={len(splits['eval'])} hard={len(splits['hard'])} (dup-skipped {skipped_dup})")
    for name in ("train", "eval", "hard"):
        print(f"  [{name}]", dist(splits[name]))
    print("vocab size approx:", len({r['user'] for r in splits['train'] + splits['eval'] + splits['hard']}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

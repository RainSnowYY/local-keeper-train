"""LocalKeeper v3 · 教师背书的标准答案库（所有修复稿由这里确定性渲染，绝不靠模型现编）.

设计原则（为什么上一版会翻车）：
  - v2 让 3B 自由写 fixed_cmd / fixed_script → 它只会背模板，遇到没见过的脚本就编（/SSG、mcx-server.exe…）
  - v3 把「开药方」变成「认病 + 抓药」：每种 Windows 高频毛病都有唯一正确的标准修复稿，
    模型在训练里学的是「看症状 → 选药方 → 填参数」，而训练数据/推理兜底都共用这里的确定性渲染。
  - 每条药方自带「大白话根因」，保证 explain/cause 是用户看得懂的人话。

本文件同时被 gen_dataset.py（造教材）和 core.py（壳层兜底）引用。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable


# --------------------------------------------------------------------------- #
# 风险判定：会改状态的命令一律 confirm（与壳层 effective_risk 保持一致）
# --------------------------------------------------------------------------- #

MUTATING_RE = re.compile(
    r"(?i)(?:(?<![\w-])(?:Remove-Item|ri|rm|del|erase|rmdir|rd|Move-Item|mi|mv|Copy-Item|cpi|cp|"
    r"Rename-Item|rni|ren|New-Item|ni|Set-Content|sc|Add-Content|ac|Out-File|Clear-Content|clc|"
    r"Set-Item|Set-ItemProperty|New-ItemProperty|Stop-Process|spps|Start-Process|saps|"
    r"Restart-Service|Stop-Service|Start-Service|Set-Service|Set-ExecutionPolicy|Unblock-File|Clear-RecycleBin|"
    r"robocopy|taskkill|tskill|takeown|icacls|setx|schtasks|kill)(?![\w-])"
    r"|\breg(?:\.exe)?\s+(?:add|delete|import)\b"
    r"|\bwinget\s+(?:install|uninstall|upgrade)\b|\bpip\s+install\b|\bnpm\s+install\b"
    r"|\bcargo\s+(?:install|fmt|fix|clean)\b"
    r"|\bgit\s+(?:push|reset|clean|checkout|commit|add|merge|rebase|pull)\b)"
)


def risk_of(cmd: str) -> str:
    return "confirm" if MUTATING_RE.search(cmd or "") else "safe_read"


# --------------------------------------------------------------------------- #
# fix_cmd 药方（等价命令替换 + PowerShell 5.1 常见坑）
# 每个函数: (params: dict) -> {"cause": str, "fixed_cmd": str, "shell": str}
# --------------------------------------------------------------------------- #


def fx_and_chain(p: dict) -> dict:
    a, b = p["first"], p["second"]
    return {
        "cause": "Windows PowerShell 5.1 不支持 && 连接命令，要改成 ; if ($?) { ... } 的顺序写法",
        "fixed_cmd": f"{a}; if ($?) {{ {b} }}",
        "shell": "powershell",
    }


def fx_or_chain(p: dict) -> dict:
    a, b = p["first"], p["second"]
    return {
        "cause": "PowerShell 5.1 不支持 ||，失败时才执行可写成 ; if (-not $?) { ... }",
        "fixed_cmd": f"{a}; if (-not $?) {{ {b} }}",
        "shell": "powershell",
    }


def fx_head(p: dict) -> dict:
    return {
        "cause": "PowerShell 没有 head 命令；看文件前几行用 Get-Content -TotalCount",
        "fixed_cmd": f"Get-Content -Path '{p['file']}' -TotalCount {p['n']} -Encoding UTF8",
        "shell": "powershell",
    }


def fx_tail(p: dict) -> dict:
    return {
        "cause": "PowerShell 没有 tail 命令；看文件最后几行用 Get-Content -Tail",
        "fixed_cmd": f"Get-Content -Path '{p['file']}' -Tail {p['n']} -Encoding UTF8",
        "shell": "powershell",
    }


def fx_cat(p: dict) -> dict:
    return {
        "cause": "PowerShell 里 cat 只是 Get-Content 的别名，显式写 Get-Content -Encoding UTF8 更稳（中文不乱码）",
        "fixed_cmd": f"Get-Content -Path '{p['file']}' -Encoding UTF8",
        "shell": "powershell",
    }


def fx_grep(p: dict) -> dict:
    return {
        "cause": "PowerShell 没有 grep；按内容搜索用 Get-ChildItem 递归配合 Select-String",
        "fixed_cmd": f"Get-ChildItem -Path '{p.get('path', '.')}' -Recurse -File | Select-String -Pattern '{p['pattern']}'",
        "shell": "powershell",
    }


def fx_ls(p: dict) -> dict:
    extra = " -Force" if p.get("all") else ""
    return {
        "cause": "PowerShell 里 ls 只是 Get-ChildItem 的别名，显式写出来最清楚",
        "fixed_cmd": f"Get-ChildItem -Path '{p.get('path', '.')}'{extra}",
        "shell": "powershell",
    }


def fx_wc_l(p: dict) -> dict:
    return {
        "cause": "PowerShell 没有 wc -l；统计行数用 Get-Content 配合 Measure-Object -Line",
        "fixed_cmd": f"(Get-Content -Path '{p['file']}' | Measure-Object -Line).Lines",
        "shell": "powershell",
    }


def fx_rm_rf(p: dict) -> dict:
    return {
        "cause": "PowerShell 删除是 Remove-Item，参数要分开写 -Recurse -Force，没有 rm -rf 这种合并写法",
        "fixed_cmd": f"Remove-Item -Path '{p['target']}' -Recurse -Force",
        "shell": "powershell",
    }


def fx_touch(p: dict) -> dict:
    return {
        "cause": "PowerShell 没有 touch；新建空文件用 New-Item -ItemType File",
        "fixed_cmd": f"New-Item -ItemType File -Path '{p['file']}' -Force",
        "shell": "powershell",
    }


def fx_mkdir(p: dict) -> dict:
    return {
        "cause": "PowerShell 新建目录用 New-Item -ItemType Directory（会自动创建多级目录）",
        "fixed_cmd": f"New-Item -ItemType Directory -Path '{p['dir']}' -Force",
        "shell": "powershell",
    }


def fx_mv(p: dict) -> dict:
    return {
        "cause": "PowerShell 移动文件用 Move-Item（-Path 源 -Destination 目标）",
        "fixed_cmd": f"Move-Item -Path '{p['src']}' -Destination '{p['dst']}'",
        "shell": "powershell",
    }


def fx_cp(p: dict) -> dict:
    return {
        "cause": "PowerShell 复制文件用 Copy-Item（-Path 源 -Destination 目标）",
        "fixed_cmd": f"Copy-Item -Path '{p['src']}' -Destination '{p['dst']}'",
        "shell": "powershell",
    }


def fx_export(p: dict) -> dict:
    return {
        "cause": "PowerShell 里没有 export；设当前会话环境变量用 $env:名字 = '值'",
        "fixed_cmd": f"$env:{p['name']} = '{p['value']}'",
        "shell": "powershell",
    }


def fx_kill_pid(p: dict) -> dict:
    return {
        "cause": "PowerShell 里结束进程用 Stop-Process -Id，没有 kill -9 那种写法",
        "fixed_cmd": f"Stop-Process -Id {p['pid']} -Force",
        "shell": "powershell",
    }


def fx_ps_aux(p: dict) -> dict:
    return {
        "cause": "PowerShell 没有 ps aux | grep；查进程用 Get-Process 再 Where-Object 过滤名字",
        "fixed_cmd": f"Get-Process | Where-Object {{ $_.ProcessName -match '{p['name']}' }}",
        "shell": "powershell",
    }


def fx_activate(p: dict) -> dict:
    venv = p.get("venv", ".venv")
    return {
        "cause": "PowerShell 要执行 .ps1 才激活虚拟环境；旧教程里的 activate 是 cmd 用的",
        "fixed_cmd": f". .\\{venv}\\Scripts\\Activate.ps1",
        "shell": "powershell",
    }


def fx_exec_policy(p: dict) -> dict:
    return {
        "cause": "系统执行策略拦了 .ps1；给当前用户放行本地脚本（RemoteSigned）即可",
        "fixed_cmd": "Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned",
        "shell": "powershell",
    }


def fx_python_utf8(p: dict) -> dict:
    script = p.get("script", "train.py")
    return {
        "cause": "Python 默认用 GBK 解码文件，而文件是 UTF-8 的；先让 Python 全程用 UTF-8 再跑",
        "fixed_cmd": f"$env:PYTHONUTF8 = '1'; $env:PYTHONIOENCODING = 'utf-8'; python {script}",
        "shell": "powershell",
    }


def fx_path_space(p: dict) -> dict:
    return {
        "cause": "路径带空格却没加引号，PowerShell 把它拆成多个参数了；用引号包住整条路径",
        "fixed_cmd": f"Set-Location -LiteralPath '{p['path']}'",
        "shell": "powershell",
    }


def fx_which(p: dict) -> dict:
    return {
        "cause": "PowerShell 查命令装在哪用 Get-Command（没有 which）",
        "fixed_cmd": f"Get-Command {p['name']} -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source",
        "shell": "powershell",
    }


def fx_git_push_rejected(p: dict) -> dict:
    return {
        "cause": "远程有本地没有的新提交（rejected, fetch first）；先拉取合并再推",
        "fixed_cmd": "git pull --rebase; if ($?) { git push }",
        "shell": "powershell",
    }


def fx_git_safe_dir(p: dict) -> dict:
    return {
        "cause": "这个仓库属于别的用户/盘符，Git 出于安全不让操作；把它加入 safe.directory 白名单",
        "fixed_cmd": f"git config --global --add safe.directory '{p['dir']}'",
        "shell": "powershell",
    }


def fx_cd_drive_cmd(p: dict) -> dict:
    return {
        "cause": "cmd 的 cd 跨盘符要加 /d，否则只换显示不换当前盘",
        "fixed_cmd": f'cd /d "{p["dir"]}"',
        "shell": "cmd",
    }


CMD_FIXES: dict[str, Callable[[dict], dict]] = {
    "and_chain": fx_and_chain,
    "or_chain": fx_or_chain,
    "head": fx_head,
    "tail": fx_tail,
    "cat": fx_cat,
    "grep": fx_grep,
    "ls": fx_ls,
    "wc_l": fx_wc_l,
    "rm_rf": fx_rm_rf,
    "touch": fx_touch,
    "mkdir": fx_mkdir,
    "mv": fx_mv,
    "cp": fx_cp,
    "export": fx_export,
    "kill_pid": fx_kill_pid,
    "ps_aux": fx_ps_aux,
    "activate": fx_activate,
    "exec_policy": fx_exec_policy,
    "python_utf8": fx_python_utf8,
    "path_space": fx_path_space,
    "which": fx_which,
    "git_push_rejected": fx_git_push_rejected,
    "git_safe_dir": fx_git_safe_dir,
    "cd_cmd": fx_cd_drive_cmd,
}


def render_cmd(recipe: str, params: dict) -> dict:
    """确定性渲染一条 fix_cmd 标准答案：{cause, fixed_cmd, shell, risk}."""
    out = CMD_FIXES[recipe](params)
    out["risk"] = risk_of(out["fixed_cmd"])
    return out


# --------------------------------------------------------------------------- #
# fix_bat / fix_ps1 药方：确定性「改写」函数，输出严格符合编码铁律的稿件
# --------------------------------------------------------------------------- #

_BAT_CHINESE_MAP = {
    "正在备份": "Backing up",
    "正在同步": "Syncing",
    "正在启动": "Starting",
    "正在清理": "Cleaning",
    "正在训练": "Training",
    "完成": "Done",
    "完成同步": "Sync done",
    "备份完成": "Backup done",
    "开始备份": "Start backup",
    "正在运行": "Running",
    "请稍等": "Please wait",
    "准备就绪": "Ready",
}


def _lines(script: str) -> list[str]:
    return script.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _join(lines: list[str]) -> str:
    text = "\n".join(l.rstrip() for l in lines).strip("\n")
    return "\r\n".join(text.split("\n")) + "\r\n"


def bx_hash_comment(p: dict) -> dict:
    src = _lines(p["original"])
    out = []
    for ln in src:
        s = ln.strip()
        if s.startswith("#"):
            if any(ord(c) > 127 for c in s) or s == "#":
                continue  # 中文/# 注释行直接删（.bat 必须纯 ASCII）
            out.append("rem " + s.lstrip("#").strip())
            continue
        out.append(ln)
    fixed = _join(out)
    return {
        "cause": "CMD 不认 # 注释，会报“# 不是内部或外部命令”；删掉这几行（要注释请用 rem）",
        "fixed_script": fixed,
        "encoding": "ascii_crlf",
    }


def bx_sleep(p: dict) -> dict:
    src = _lines(p["original"])
    fixed_lines = []
    for ln in src:
        m = re.match(r"(?i)^\s*sleep\s+(\d+)\s*$", ln)
        fixed_lines.append(f"timeout /t {m.group(1)} /nobreak >nul" if m else ln)
    return {
        "cause": "Windows 批处理没有 Linux 的 sleep；等待 N 秒要写 timeout /t N /nobreak >nul",
        "fixed_script": _join(fixed_lines),
        "encoding": "ascii_crlf",
    }


def bx_path_append(p: dict) -> dict:
    new = p["dir"]
    src = _lines(p["original"])
    out = []
    for ln in src:
        if re.match(r"(?im)^\s*set\s+PATH\s*=", ln):
            out.append(f'set "PATH={new};%PATH%"')
        else:
            out.append(ln)
    return {
        "cause": "set PATH=C:\\tools 会把系统原 PATH 全盖掉，后面的命令都找不到；要写成带引号的 set \"PATH=新路径;%PATH%\" 追加",
        "fixed_script": _join(out),
        "encoding": "ascii_crlf",
    }


def bx_call_sub(p: dict) -> dict:
    src = _lines(p["original"])
    out = ["@echo off", 'cd /d "%~dp0"']
    for ln in src:
        s = ln.strip()
        if s.lower() in ("@echo off", "pause", ""):
            continue
        m = re.match(r"(?i)^([\w.-]+\.bat)$", s)
        out.append(f'call "%~dp0{m.group(1)}"' if m else ln)
    out.append("pause")
    return {
        "cause": "批处理里直接写另一个 .bat 会把控制权交出去、后面的不再执行；要用 call 调用它",
        "fixed_script": _join(out),
        "encoding": "ascii_crlf",
    }


def bx_cd_drive(p: dict) -> dict:
    src = _lines(p["original"])
    out = []
    for ln in src:
        m = re.match(r"(?i)^\s*cd\s+([A-Za-z]:\\[^\s].*)$", ln)
        if m and "/d" not in ln.lower():
            out.append(f'cd /d "{m.group(1)}"')
        else:
            out.append(ln)
    return {
        "cause": "cmd 的 cd 跨盘符要加 /d，否则切不到那个盘；路径带空格还要加引号",
        "fixed_script": _join(out),
        "encoding": "ascii_crlf",
    }


def bx_start_title(p: dict) -> dict:
    src = _lines(p["original"])
    out = []
    for ln in src:
        m = re.match(r'(?i)^\s*start\s+"([^"]+\.exe[^"]*)"(.*)$', ln)
        if m and m.group(1).lower().endswith(".exe"):
            out.append(f'start "" "{m.group(1)}"{m.group(2)}')
        else:
            out.append(ln)
    return {
        "cause": "start 的第一个引号参数会被当成窗口标题；路径前要先留一个空标题 \"\"，写成 start \"\" \"路径\"",
        "fixed_script": _join(out),
        "encoding": "ascii_crlf",
    }


def bx_robocopy_guard(p: dict) -> dict:
    src = _lines(p["original"])
    out = []
    for ln in src:
        out.append(ln)
        if re.match(r"(?i)^\s*robocopy\b", ln):
            out += [
                "if errorlevel 8 (",
                "    echo [ERROR] Copy failed, skip the next step.",
                "    pause",
                "    exit /b 1",
                ")",
            ]
    return {
        "cause": "robocopy 失败后批处理还会继续往下跑（比如接着删源目录）；后面立刻检查 if errorlevel 8 提前退出",
        "fixed_script": _join(out),
        "encoding": "ascii_crlf",
    }


def bx_delayed_expansion(p: dict) -> dict:
    var = p["var"]
    item = p.get("item", "%%f")
    src = _lines(p["original"])
    out = []
    inserted = False
    for ln in src:
        if not inserted and ln.strip().lower() == "@echo off":
            out.append(ln)
            out.append("setlocal enabledelayedexpansion")
            inserted = True
            continue
        out.append(ln.replace(f"%{var}%", f"!{var}!"))
    if not inserted:
        out.insert(0, "setlocal enabledelayedexpansion")
    return {
        "cause": f"括号块里的 %{var}% 在解析时就被展开了，拿到的是旧值；加 setlocal enabledelayedexpansion 并用 !{var}! 取值",
        "fixed_script": _join(out),
        "encoding": "ascii_crlf",
    }


def bx_env_set(p: dict) -> dict:
    name, value = p["name"], p["value"]
    src = _lines(p["original"])
    out = [f'set "{name}={value}"' if re.match(rf"(?i)^\s*{re.escape(name)}\s*=", ln) else ln for ln in src]
    return {
        "cause": f"批处理里设环境变量要写 set \"{name}=值\"，直接写 {name}=值 会被当成命令",
        "fixed_script": _join(out),
        "encoding": "ascii_crlf",
    }


def bx_venv_call(p: dict) -> dict:
    src = _lines(p["original"])
    out = []
    for ln in src:
        if "activate" in ln.lower() and ln.strip().lower().startswith((".venv", "call ")) is False and ln.strip().startswith("."):
            out.append("call " + ln.strip())
        elif ln.strip().lower() == ".venv\\scripts\\activate":
            out.append("call .venv\\Scripts\\activate.bat")
        else:
            out.append(ln)
    if not any("activate.bat" in l.lower() for l in out):
        out = [ln for ln in out]
    fixed = _join(out)
    return {
        "cause": "批处理激活虚拟环境要写 call .venv\\Scripts\\activate.bat，否则激活后后面的命令不执行",
        "fixed_script": fixed,
        "encoding": "ascii_crlf",
    }


def bx_ps_file(p: dict) -> dict:
    src = _lines(p["original"])
    out = []
    for ln in src:
        m = re.match(r"(?i)^\s*powershell(?:\.exe)?\s+-File\s+(.+)$", ln)
        if m:
            target = m.group(1).strip().strip('"')
            out.append(f'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0{target.replace("%~dp0","")}"')
        else:
            out.append(ln)
    return {
        "cause": "默认执行策略会拦 .ps1，窗口一闪而过看不出原因；启动时加 -NoProfile -ExecutionPolicy Bypass 并带上出错暂停",
        "fixed_script": _join(out),
        "encoding": "ascii_crlf",
    }


def bx_chinese_echo(p: dict) -> dict:
    src = _lines(p["original"])
    out = []
    for ln in src:
        if any(ord(c) > 127 for c in ln):
            m = re.match(r"(?i)^(\s*echo\.?\s+)(.+)$", ln)
            if m:
                zh = m.group(2).strip(" .!！。")
                zh = re.sub(r"[.．…]+$", "", zh)
                en = _BAT_CHINESE_MAP.get(zh)
                out.append(f"{m.group(1).rstrip()} {en}" if en else "echo [OK]")
            else:
                out.append("".join(c if ord(c) < 128 else "" for c in ln))
        else:
            out.append(ln)
    return {
        "cause": "这个 .bat 里的中文提示是 UTF-8，cmd 默认按 GBK 读会乱码；.bat 最稳是纯 ASCII，提示语改成英文",
        "fixed_script": _join(out),
        "encoding": "ascii_crlf",
    }


# ps1（encoding = utf8_bom_crlf）


def bx_ps1_outfile(p: dict) -> dict:
    path, var = p.get("out", "result.json"), p.get("var", "$text")
    fixed = (
        f"[System.IO.File]::WriteAllText((Join-Path $PSScriptRoot '{path}'), {var}, "
        "(New-Object System.Text.UTF8Encoding($false)))\r\n"
    )
    return {
        "cause": "PS 5.1 的 Out-File -Encoding UTF8 会带 BOM、默认还会写 UTF-16；要无 BOM UTF-8 用 .NET WriteAllText + UTF8Encoding($false)",
        "fixed_script": fixed,
        "encoding": "utf8_bom_crlf",
    }


def bx_ps1_psscriptroot(p: dict) -> dict:
    fname = p["file"]
    return {
        "cause": "双击/从别处调用时当前目录不是脚本目录，相对路径会找不到；用 $PSScriptRoot 定位同目录文件",
        "fixed_script": f"Set-Location $PSScriptRoot\r\n$cfg = Get-Content -Path (Join-Path $PSScriptRoot '{fname}') -Raw -Encoding UTF8\r\n",
        "encoding": "utf8_bom_crlf",
    }


def bx_ps1_and_chain(p: dict) -> dict:
    return {
        "cause": "PowerShell 5.1 不支持 &&；拆成两行并检查 $LASTEXITCODE，失败就停",
        "fixed_script": (
            f"Set-Location $PSScriptRoot\r\n{p['first']}\r\n"
            'if ($LASTEXITCODE -ne 0) { throw "first step failed: $LASTEXITCODE" }\r\n'
            f"{p['second']}\r\n"
        ),
        "encoding": "utf8_bom_crlf",
    }


def bx_ps1_tls12(p: dict) -> dict:
    return {
        "cause": "PowerShell 5.1 默认用旧版 TLS，下载会报安全通道错误；先切到 TLS 1.2 再下载",
        "fixed_script": (
            "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12\r\n"
            "$ProgressPreference = 'SilentlyContinue'\r\n"
            f"Invoke-WebRequest -Uri '{p['url']}' -OutFile '{p['out']}'\r\n"
        ),
        "encoding": "utf8_bom_crlf",
    }


def bx_ps1_count_array(p: dict) -> dict:
    pat = p.get("pattern", "*.md")
    return {
        "cause": "只有一个结果时 .Count 会为空（PS 5.1 老毛病）；先用 @() 包成数组再数",
        "fixed_script": f"$files = @(Get-ChildItem -Filter '{pat}')\r\nWrite-Host \"Found $($files.Count) files.\"\r\n",
        "encoding": "utf8_bom_crlf",
    }


def bx_ps1_stop_silent(p: dict) -> dict:
    name = p.get("name", "llama-server")
    return {
        "cause": "进程不存在时 Stop-Process 会满屏红字；先用 -ErrorAction SilentlyContinue 查，存在再杀",
        "fixed_script": (
            f"$p = Get-Process -Name '{name}' -ErrorAction SilentlyContinue\r\n"
            "if ($p) {\r\n    $p | Stop-Process -Force\r\n    Write-Host 'stopped'\r\n}\r\n"
        ),
        "encoding": "utf8_bom_crlf",
    }


def bx_ps1_double_quote_cn(p: dict) -> dict:
    return {
        "cause": "PS 5.1 把无 BOM 的 UTF-8 脚本当 GBK 读，中文双引号被截断报“字符串缺少终止符”；.ps1 要么 UTF-8 BOM 存，要么提示语用英文",
        "fixed_script": f"Set-Location $PSScriptRoot\r\nWrite-Host \"{p.get('english', 'Syncing files...')}\"\r\n{p.get('body', '')}",
        "encoding": "utf8_bom_crlf",
    }


BAT_FIXES: dict[str, Callable[[dict], dict]] = {
    "hash_comment": bx_hash_comment,
    "sleep": bx_sleep,
    "path_append": bx_path_append,
    "call_sub": bx_call_sub,
    "cd_drive": bx_cd_drive,
    "start_title": bx_start_title,
    "robocopy_guard": bx_robocopy_guard,
    "delayed_expansion": bx_delayed_expansion,
    "env_set": bx_env_set,
    "venv_call": bx_venv_call,
    "ps_file": bx_ps_file,
    "chinese_echo": bx_chinese_echo,
    "ps1_outfile": bx_ps1_outfile,
    "ps1_psscriptroot": bx_ps1_psscriptroot,
    "ps1_and_chain": bx_ps1_and_chain,
    "ps1_tls12": bx_ps1_tls12,
    "ps1_count_array": bx_ps1_count_array,
    "ps1_stop_silent": bx_ps1_stop_silent,
    "ps1_double_quote_cn": bx_ps1_double_quote_cn,
}


def render_bat(recipe: str, params: dict) -> dict:
    """确定性渲染一条 fix_bat 标准答案：{cause, fixed_script, encoding}."""
    out = BAT_FIXES[recipe](params)
    out["risk"] = "confirm"
    return out


# --------------------------------------------------------------------------- #
# v3 System Prompt（写进 v3/system_prompt.txt，训练与推理共用）
# --------------------------------------------------------------------------- #

SYSTEM_PROMPT_V3 = (
    "你是用户的 Windows 本机小管家（LocalKeeper）。你只输出合法 JSON，不闲聊。\n"
    "输出格式：\n"
    "{\"action\":\"find|cmd|fix_cmd|fix_bat|script|clarify\",\"risk\":\"safe_read|confirm\",\"payload\":{...},\"explain\":\"一句用户看得懂的大白话\"}\n"
    "硬规则：\n"
    "1. find(safe_read)：payload={\"es_query\",\"alias_hint\"}，es_query 用 2~4 个最能命中的词/后缀（多个用 | 连接），严禁编造绝对路径。\n"
    "2. cmd(safe_read|confirm)：payload={\"ps\"}，只写 Windows PowerShell 5.1 能直接运行的命令；会改文件/进程/服务的标 confirm 并给 dry_run_ps。\n"
    "3. fix_cmd(safe_read|confirm)：payload={\"cause\",\"fixed_cmd\",\"shell\"}；只给 Windows PowerShell 5.1 能直接运行的正确命令，根因用大白话。改文件的标 confirm。\n"
    "4. fix_bat(confirm)：payload={\"cause\",\"encoding\",\"fixed_script\",\"backup_first\":true}；.bat 用 ascii_crlf 且脚本必须纯 ASCII（提示语用英文）；.ps1 用 utf8_bom_crlf。\n"
    "5. script(safe_read|confirm)：payload={\"preset\",\"params\",\"dry_run\"}；preset 只能是 clean_bg_procs / sweep_safe_junk / sync_to_gdrive / check_port_kill / env_health_check / quick_backup_file / custom。\n"
    "6. clarify(safe_read)：payload={\"question\",\"escalate_to_big_model\"}；没听清、有歧义、危险或超出你能力时用，问句要具体，不要硬猜。\n"
    "说话要求：explain 和 cause 用一句用户一听就懂的话（少术语、说清“是什么问题/要做什么”）；没把握就 clarify 并 escalate_to_big_model=true，禁止编造命令、路径或参数。"
)

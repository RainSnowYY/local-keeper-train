# LocalKeeper v3 · 「小徒弟」重修班（教师：小D）

> 一句话：v2 只教会了它「格式」，没教会它「干活」。v3 把岗位从「自由开药方」改成「**认病 → 抓药 → 填参数**」：
> 每种 Windows 高频毛病都有**唯一正确的标准修复稿**（`recipes.py` 确定性渲染），模型学的是在教材里选对药方，**不再靠它自由发明脚本**。

## 为什么上一版不行（诊断书）
1. **岗位设计错了**：`fix_bat` / `fix_cmd` 的 payload 是自由文本（fixed_script / fixed_cmd），等于让 3B 裸写代码 —— 它只会背模板，遇到新脚本就编（`/SSG`、`mcx-server.exe`、把 PowerShell 写进 .bat）。
2. **教材太薄且没有标准答案**：232 条、模板重复、修复稿靠手写；**考试只验字段名不验内容对错**，所以「Action 84.6% / Payload 97%」好看但没用。
3. **说不人话**：`explain/cause` 参差不齐，术语多。

## v3 改了什么
| 项 | v2（旧） | v3（新） |
|---|---|---|
| 修复类答案 | 模型自由写 | **`recipes.py` 标准药方库确定性渲染**（48 个 fix_cmd 药方 + 19 个 bat/ps1 病方），训练/考试全用它 |
| 教材规模 | 232 条 | **train 1091 / eval 110 / hard 127**（+ 口语前缀后缀变体，hard 集用**训练期没出现过的开场白**考泛化） |
| 风险标注 | 靠人工感觉 | **`risk_of(cmd)` 规则统一判定**：会改状态的一律 confirm（与运行时安全兜底同源） |
| 考试 | 四维（格式） | **六维**：JSON / Action / Risk / Payload / **内容命中**（fixed_cmd、fixed_script、preset+params 真对得上）/ **HARD 新说法** |
| 基座 | Qwen2.5-3B | **Qwen3-4B-Instruct-2507**（Q4 ≈2.5GB 仍适配 RTX 5060 8GB；失败自动退回 3B） |
| 说话 | 随缘 | System Prompt 明令：`explain/cause` 用一句用户听得懂的大白话；没把握就 `clarify + escalate`，**禁止编造** |

## 文件
```
v3/
├─ recipes.py            标准药方库（fix_cmd 24 组 / fix_bat+ps1 19 组 / risk 规则 / SYSTEM_PROMPT_V3）
├─ gen_dataset.py        教材工厂：场景表 × 口语变体 → train/eval/hard_eval（可重复生成，seed 固定）
├─ make_notebook.py      生成 Colab 笔记本的脚本（改题就在这改）
├─ system_prompt.txt     v3 训练/推理共用 System Prompt
├─ train_colab_v3.ipynb  ⭐ 直接丢 Colab 跑的 v3 训练 + 六维考试 + 自动判定 PASS/FAIL
└─ dataset/
   ├─ train.jsonl / eval.jsonl / hard_eval.jsonl
```

## 怎么跑（你只需要点 Colab）
1. 把整个 `E:\WorkBuddy\LocalKeeper\v3\` 文件夹复制到云盘：`G:\我的云端硬盘\LocalKeeper\v3\`（**含 dataset/**，同步完成后再开跑）
2. 用 Colab 打开 `G:\我的云端硬盘\LocalKeeper\v3\train_colab_v3.ipynb`（运行环境选 **L4 GPU**）
3. 全部运行（约 15–25 分钟）。看 Cell 6 末尾：
   - `PASS ✅` → Cell 7 会把 `models/local-keeper-4b-q4_k_m.gguf`（和 `v3/adapter/`）写回云盘 → 拷到本机 `E:\WorkBuddy\LocalKeeper\models\`，把 `v3/system_prompt.txt` 覆盖 `system_prompt.txt`（或设环境变量 `LK_PROMPT_FILE`），重启服务即切换
   - `FAIL ❌` → 把打印出的错例抄给我，我改教材/药方重生成
- 门槛（老师定的，没过不准上岗）：`JSON≥99% · Action≥95% · Risk≥95% · Payload≥99% · 内容命中≥88% · HARD-Action≥85%`

## 老师的话（关于「抄给大模型」）
- 「抄给大模型」应该只在**超纲/没把握**时出现（旅行攻略、改架构、查毒），不该是日常结尾。
- v3 的硬规矩：**不认识就 clarify，不许硬编**；壳层（`core.py`）已加：改动型命令强制 confirm、修复稿体检（PowerShell 混进 .bat 直接警告）、拖入脚本先做静态体检给「症状句」、原话点名文件名精确检索前置、别名相关性校验。

## 为什么没直接上 7B
7B Q4 常驻 ~4.7GB 显存 + 桌面 2.4GB 会顶到 8GB 上限，你现在还要用 Everything/浏览器；4B Q4 ~2.5GB 是「能力明显上台阶 & 8GB 还能常驻」的折中。等以后换 16GB+ 显卡，这份教材/笔记本把 `CANDIDATES` 第一项改成 `unsloth/Qwen2.5-7B-Instruct-bnb-4bit` 即可直升。

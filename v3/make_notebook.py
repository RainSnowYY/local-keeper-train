"""Build v3/train_colab_v3.ipynb (Colab L4 notebook) without hand-writing JSON."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def md(s):
    return {"cell_type": "markdown", "metadata": {}, "source": s.splitlines(keepends=True)}


def code(s):
    return {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": s.strip("\n").splitlines(keepends=True)}


cells = [
    md(
        """# LocalKeeper v3 · 认病 + 抓药（给「小徒弟」的正规教材训练）

**为什么要重练（老师说）**：v2 教的是「输出格式」，没教「把活干对」。让 3B 自由发明修脚本的稿子，它只会编。
v3 换岗位：**我们先写好每个常见病的标准药方（`v3/recipes.py` 确定性渲染），模型学的是「看症状 → 选药方 → 填参数」**；训练/考试 100% 用同一套标准答案，绝无错题。

- 基座：`unsloth/Qwen3-4B-Instruct-2507-bnb-4bit`（4B，Q4 量化约 2.5GB，RTX 5060 8GB 仍可常驻；比 3B 明显更能听懂人话）
- 数据：`v3/dataset/train.jsonl`（1091）/ `eval.jsonl`（110）/ `hard_eval.jsonl`（127，用没见过的口语开头考泛化）
- 训练：LoRA r=16 / α=32，response-only loss，`MAX_SEQ_LENGTH=1536`，4 epoch，lr 1.5e-4
- 考试：六维（JSON / Action / Risk / Payload / **内容命中** / 硬留出泛化）+ 自动判定「能不能替换旧模型」
- 产物：`models/local-keeper-4b-q4_k_m.gguf` + LoRA adapter（写到 Google Drive）
"""
    ),
    code(
        """# 1. 检查 L4 GPU 并安装 Unsloth
!nvidia-smi
!pip install -q unsloth
"""
    ),
    code(
        """# 2. 挂载 Google Drive（保存模型用）；教材自动从 GitHub 仓库拉取，不怕云盘里没有 v3
import os
from google.colab import drive
try:
    drive.mount('/content/drive')
except Exception as e:
    print('云盘未挂载（仍可训练，但模型存 /content）:', e)

REPO_RAW = 'https://raw.githubusercontent.com/RainSnowYY/local-keeper-train/main/v3'
PROJECT_DIR = '/content/drive/MyDrive/LocalKeeper'
DRIVE_OK = os.path.isdir(PROJECT_DIR)
LOCAL_V3 = '/content/lk_v3'

# 优先用云盘里的 v3 数据，没有就从 GitHub 拉
def _ensure_v3():
    drive_ok = all(os.path.exists(os.path.join(PROJECT_DIR, 'v3', rel)) for rel in
                   ['system_prompt.txt', 'dataset/train.jsonl', 'dataset/eval.jsonl', 'dataset/hard_eval.jsonl'])
    if drive_ok:
        return os.path.join(PROJECT_DIR, 'v3')
    os.makedirs(os.path.join(LOCAL_V3, 'dataset'), exist_ok=True)
    import urllib.request
    for rel in ['system_prompt.txt', 'dataset/train.jsonl', 'dataset/eval.jsonl', 'dataset/hard_eval.jsonl']:
        dst = os.path.join(LOCAL_V3, rel)
        urllib.request.urlretrieve(f'{REPO_RAW}/{rel}', dst)
    print('已从 GitHub 拉取教材到', LOCAL_V3)
    return LOCAL_V3

V3_DIR = _ensure_v3()
DATA_DIR = os.path.join(V3_DIR, 'dataset')
TRAIN_PATH = os.path.join(DATA_DIR, 'train.jsonl')
EVAL_PATH = os.path.join(DATA_DIR, 'eval.jsonl')
HARD_PATH = os.path.join(DATA_DIR, 'hard_eval.jsonl')
PROMPT_PATH = os.path.join(V3_DIR, 'system_prompt.txt')
OUTPUT_DIR = os.path.join(PROJECT_DIR, 'models') if DRIVE_OK else '/content/lk_output'
ADAPTER_DIR = os.path.join(PROJECT_DIR, 'v3', 'adapter') if DRIVE_OK else '/content/lk_output/adapter'
os.makedirs(OUTPUT_DIR, exist_ok=True)
for p in (TRAIN_PATH, EVAL_PATH, HARD_PATH, PROMPT_PATH):
    assert os.path.exists(p), f'缺少文件: {p}'
print('V3_DIR:', V3_DIR)
print('输出目录:', OUTPUT_DIR, '| 云盘可用:', DRIVE_OK)
print('训练/验证/硬留出:', sum(1 for _ in open(TRAIN_PATH, encoding='utf-8')), '/',
      sum(1 for _ in open(EVAL_PATH, encoding='utf-8')), '/',
      sum(1 for _ in open(HARD_PATH, encoding='utf-8')))
"""
    ),
    code(
        """# 3. 加载基座（Qwen3-4B-Instruct-2507，失败自动退回 Qwen2.5-3B-Instruct）并挂 LoRA
import torch
try:
    import torch._dynamo.convert_frame as cf
    if not hasattr(cf, 'convert_frame_assert'):
        cf.convert_frame_assert = cf.convert_frame
except Exception:
    pass

from unsloth import FastLanguageModel
from unsloth.chat_templates import get_chat_template

CANDIDATES = ['unsloth/Qwen3-4B-Instruct-2507-bnb-4bit', 'unsloth/Qwen2.5-3B-Instruct-bnb-4bit']
MODEL_NAME, CHAT_TEMPLATE = None, None
MAX_SEQ_LENGTH = 1536
model = tokenizer = None
for cand in CANDIDATES:
    try:
        model, tokenizer = FastLanguageModel.from_pretrained(
            model_name=cand, max_seq_length=MAX_SEQ_LENGTH, dtype=None, load_in_4bit=True)
        MODEL_NAME = cand
        CHAT_TEMPLATE = 'qwen-3' if 'Qwen3' in cand else 'qwen-2.5'
        break
    except Exception as e:
        print('load failed:', cand, '->', repr(e)[:200])
assert model is not None, '基座模型都没加载成功，检查网络/配额'
try:
    tokenizer = get_chat_template(tokenizer, chat_template=CHAT_TEMPLATE)
except Exception as e:
    print('chat template fallback to model default:', repr(e)[:200])

model = FastLanguageModel.get_peft_model(
    model,
    r=16,
    target_modules=['q_proj', 'k_proj', 'v_proj', 'o_proj', 'gate_proj', 'up_proj', 'down_proj'],
    lora_alpha=32,
    lora_dropout=0,
    bias='none',
    use_gradient_checkpointing='unsloth',
    random_state=42,
)
print('BASE =', MODEL_NAME)
"""
    ),
    code(
        """# 4. 读 v3 教材并格式化成对话模板
import json
from datasets import Dataset

SYSTEM_PROMPT = open(PROMPT_PATH, encoding='utf-8').read().strip()
train_rows = [json.loads(l) for l in open(TRAIN_PATH, encoding='utf-8') if l.strip()]
eval_rows = [json.loads(l) for l in open(EVAL_PATH, encoding='utf-8') if l.strip()]
hard_rows = [json.loads(l) for l in open(HARD_PATH, encoding='utf-8') if l.strip()]
print(f'train={len(train_rows)} eval={len(eval_rows)} hard={len(hard_rows)} | prompt chars={len(SYSTEM_PROMPT)}')

def format_chat(ex):
    msgs = [
        {'role': 'system', 'content': SYSTEM_PROMPT},
        {'role': 'user', 'content': ex['user']},
        {'role': 'assistant', 'content': ex['assistant']},
    ]
    return {'text': tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=False)}

train_dataset = Dataset.from_list(train_rows).map(format_chat)
print(train_dataset[0]['text'][:300])
"""
    ),
    code(
        """# 5. 启动 L4 bf16 微调（4 epoch, response-only）
from trl import SFTTrainer, SFTConfig
from unsloth import is_bfloat16_supported
from unsloth.chat_templates import train_on_responses_only

trainer = SFTTrainer(
    model=model,
    tokenizer=tokenizer,
    train_dataset=train_dataset,
    dataset_text_field='text',
    max_seq_length=MAX_SEQ_LENGTH,
    packing=False,
    args=SFTConfig(
        per_device_train_batch_size=4,
        gradient_accumulation_steps=4,
        warmup_ratio=0.08,
        num_train_epochs=4,
        learning_rate=1.5e-4,
        bf16=is_bfloat16_supported(),
        fp16=not is_bfloat16_supported(),
        logging_steps=10,
        optim='adamw_8bit',
        weight_decay=0.01,
        lr_scheduler_type='cosine',
        seed=42,
        output_dir='outputs_v3',
        report_to='none',
    ),
)
trainer = train_on_responses_only(
    trainer,
    instruction_part='<|im_start|>user\\n',
    response_part='<|im_start|>assistant\\n',
)
trainer.train()
"""
    ),
    code(
        """# 6. 六维考试：JSON / Action / Risk / Payload / 内容命中 / 未见过说法(hard)
import json, re
FastLanguageModel.for_inference(model)

REQ_KEYS = {
    'find': {'es_query', 'alias_hint'},
    'cmd': {'ps'},
    'fix_cmd': {'cause', 'fixed_cmd', 'shell'},
    'fix_bat': {'cause', 'encoding', 'fixed_script', 'backup_first'},
    'script': {'preset', 'params', 'dry_run'},
    'clarify': {'question', 'escalate_to_big_model'},
}

def norm(s):
    return re.sub(r'\\s+', ' ', str(s or '')).strip().lower()

def sem_ok(exp, pred):
    a = exp.get('action')
    if pred.get('action') != a:
        return False
    pe, pp = exp.get('payload') or {}, pred.get('payload') or {}
    if a == 'find':
        return pp.get('alias_hint') == pe.get('alias_hint') and bool(pp.get('es_query'))
    if a == 'cmd':
        return norm(pp.get('ps')) == norm(pe.get('ps')) and pred.get('risk') == exp.get('risk')
    if a == 'fix_cmd':
        return norm(pp.get('fixed_cmd')) == norm(pe.get('fixed_cmd')) and pp.get('shell') == pe.get('shell')
    if a == 'fix_bat':
        return pp.get('encoding') == pe.get('encoding') and norm(pp.get('fixed_script')) == norm(pe.get('fixed_script'))
    if a == 'script':
        return pp.get('preset') == pe.get('preset') and pp.get('params') == pe.get('params')
    if a == 'clarify':
        return bool(pp.get('escalate_to_big_model')) == bool(pe.get('escalate_to_big_model'))
    return False

def run_eval(rows, label, dump=6):
    valid = act = risk = pay = sem = 0
    bad = []
    for row in rows:
        exp_raw = json.loads(row['assistant'])
        msgs = [{'role': 'system', 'content': SYSTEM_PROMPT}, {'role': 'user', 'content': row['user']}]
        inputs = tokenizer.apply_chat_template(msgs, tokenize=True, add_generation_prompt=True, return_tensors='pt').to('cuda')
        out = model.generate(input_ids=inputs, max_new_tokens=420, do_sample=False, use_cache=True)
        reply = tokenizer.decode(out[0][inputs.shape[-1]:], skip_special_tokens=True).strip()
        try:
            pred = json.loads(reply)
            valid += 1
            if pred.get('action') == exp_raw['action']: act += 1
            if pred.get('risk') == exp_raw['risk']: risk += 1
            p = pred.get('payload') or {}
            req = REQ_KEYS.get(pred.get('action'), set())
            if isinstance(p, dict) and req.issubset(set(p.keys())): pay += 1
            ok = sem_ok(exp_raw, pred)
            if ok: sem += 1
            if (not ok or pred.get('risk') != exp_raw['risk']) and len(bad) < dump:
                bad.append((row['user'][:46], exp_raw.get('action'), pred.get('action'), 'sem_ok' if ok else 'sem_MISS'))
        except Exception:
            if len(bad) < dump:
                bad.append((row['user'][:46], exp_raw.get('action'), 'BAD_JSON', reply[:60]))
    n = len(rows)
    print(f'[{label}] n={n} | JSON {valid/n*100:.1f}% | Action {act/n*100:.1f}% | Risk {risk/n*100:.1f}% | Payload {pay/n*100:.1f}% | 内容命中 {sem/n*100:.1f}%')
    for b in bad:
        print('   !', b)
    return dict(n=n, json=valid/n, action=act/n, risk=risk/n, payload=pay/n, sem=sem/n)

r_eval = run_eval(eval_rows, 'EVAL')
r_hard = run_eval(hard_rows, 'HARD(新说法)')
gate = (r_eval['json'] >= 0.99 and r_eval['action'] >= 0.95 and r_eval['risk'] >= 0.95
        and r_eval['payload'] >= 0.99 and r_eval['sem'] >= 0.88 and r_hard['action'] >= 0.85)
print('\\n=== 能否替换旧模型（老师定的门槛）:', 'PASS ✅' if gate else 'FAIL ❌ 先别替换，把错例发我调教材 ===')
print('门槛: JSON>=99  Action>=95  Risk>=95  Payload>=99  内容命中>=88  HARD-Action>=85')
"""
    ),
    code(
        """# 7. 导出 Q4_K_M GGUF 到 Google Drive（文件名 local-keeper-4b-q4_k_m.gguf）
import glob, shutil, subprocess

GGUF_LOCAL_DIR = 'local_keeper_gguf_v3'
model.save_pretrained_gguf(GGUF_LOCAL_DIR, tokenizer, quantization_method='q4_k_m')
q4 = glob.glob(f'{GGUF_LOCAL_DIR}/*q4_k_m*.gguf') or glob.glob(f'{GGUF_LOCAL_DIR}/*Q4_K_M*.gguf')
assert q4, f'未找到 q4_k_m: ' + str(os.listdir(GGUF_LOCAL_DIR))
tag = '4b' if '4B' in MODEL_NAME else '3b'
dst = os.path.join(OUTPUT_DIR, f'local-keeper-{tag}-q4_k_m.gguf')
shutil.copy2(q4[0], dst)
print(f'已导出: {dst} ({os.path.getsize(dst)/1024/1024:.1f} MB)')

# LoRA adapter 也存一份（方便以后二改）
adapter_dir = ADAPTER_DIR
os.makedirs(adapter_dir, exist_ok=True)
model.save_pretrained(adapter_dir)
tokenizer.save_pretrained(adapter_dir)
print('adapter saved ->', adapter_dir)
print('Cloud Drive 已同步:', DRIVE_OK, '| 如为 False 请到 /content/lk_output 下载模型')
"""
    ),
]

nb = {
    "cells": cells,
    "metadata": {
        "accelerator": "GPU",
        "colab": {"provenance": []},
        "kernelspec": {"display_name": "Python 3", "name": "python3"},
        "language_info": {"name": "python"},
    },
    "nbformat": 4,
    "nbformat_minor": 0,
}
out = HERE / "train_colab_v3.ipynb"
out.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
print("wrote", out, out.stat().st_size, "bytes | cells:", len(cells))

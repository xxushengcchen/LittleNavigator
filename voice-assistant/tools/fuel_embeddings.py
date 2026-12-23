"""燃油基准可选编码器。仅显式 --download 会联网，产品不导入此模块。

在 voice-assistant 目录运行：
    python -m pip install -r tools/requirements-fuel-bench.txt
    python -m tools.fuel_embeddings --download
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
import hashlib
from pathlib import Path
from typing import TYPE_CHECKING
import urllib.request

if TYPE_CHECKING:
    import numpy as np


DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "tmp" / "fuel-models"
# 按 Hugging Face 提交固定分词器与权重，不下载代码或 pickle。
_MODELS = {
    "bge": (
        "Xenova/bge-small-zh-v1.5/resolve/75c43b069aac4d136ba6bc1122f995fedcfd2781",
        {
            "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
            "onnx/model_int8.onnx": "b9837c19ce154ff0726d398ee77abbc03a7faf0476c6f93016c84e531be7ebb5",
        },
    ),
    "m2v": (
        "Jarbas/m2v-256-bge-large-zh-v1.5/resolve/d6077ad77a6beec8b500f1112e9a68c21020fca0",
        {
            "tokenizer.json": "fb76c4de11718af89987af8263ebd7254cc1fc1da6db3b21e9dcb4cc5bf47dc9",
            "model.safetensors": "219ee3b05001236fd533ac80d392b5fb1e24fbca1f3af513723b97ff89cc8bd8",
        },
    ),
}


def _files(name: str, root: Path, *, download: bool = False) -> Path:
    if name not in _MODELS:
        raise ValueError(f"未知模型 {name}")
    repo, entries = _MODELS[name]
    folder = root / name
    for filename, expected in entries.items():
        path = folder / Path(filename).name
        if path.exists():
            with path.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            if digest != expected:
                raise ValueError(f"文件校验失败，未覆盖 {path}")
            continue
        if not download:
            raise FileNotFoundError(f"未找到 {path}，请先运行 python -m tools.fuel_embeddings --download")
        url = f"https://huggingface.co/{repo}/{filename}"
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read(25_000_000)
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"下载校验失败 {filename}")
        folder.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f:
            f.write(data)
    return folder


def load_encoder(name: str, root: Path = DEFAULT_ROOT) -> Callable[[list[str]], np.ndarray]:
    """只从本地加载。逐句处理，避免 BGE 动态量化受同批其他句子影响。"""
    folder = _files(name, root)
    import numpy as np
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    if name == "bge":
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        for pool in ("intra_op", "inter_op"):
            options.add_session_config_entry(f"session.{pool}.allow_spinning", "0")
        session = ort.InferenceSession(str(folder / "model_int8.onnx"), options,
                                       providers=["CPUExecutionProvider"])
        tokenizer.enable_truncation(max_length=512)
        width = 512

        # 短问句对短问句，无检索指令，取末层 CLS。
        # https://huggingface.co/BAAI/bge-small-zh-v1.5#using-huggingface-transformers
        def vector(text: str) -> np.ndarray:
            tokens = tokenizer.encode(text)
            inputs = {
                "input_ids": np.asarray([tokens.ids], dtype=np.int64),
                "attention_mask": np.asarray([tokens.attention_mask], dtype=np.int64),
                "token_type_ids": np.asarray([tokens.type_ids], dtype=np.int64),
            }
            return session.run(["last_hidden_state"], inputs)[0][0, 0]
    else:
        from safetensors.numpy import load_file

        table = load_file(str(folder / "model.safetensors"))["embeddings"]
        if table.shape != (tokenizer.get_vocab_size(), 256):
            raise ValueError("Model2Vec 分词器与词向量表不匹配")
        width = table.shape[1]
        unk = tokenizer.token_to_id(tokenizer.model.unk_token)

        # StaticModel 不添加特殊符号，去掉未知词，取词向量均值。
        # https://github.com/MinishLab/model2vec/blob/v0.5.0/model2vec/model.py
        def vector(text: str) -> np.ndarray:
            tokens = tokenizer.encode(text, add_special_tokens=False)
            ids = [i for i in tokens.ids if i != unk]
            if not ids:
                return np.zeros(width, dtype=np.float32)
            return table[ids].mean(axis=0, dtype=np.float32)

    def encode(texts: list[str]) -> np.ndarray:
        rows = np.empty((len(texts), width), dtype=np.float32)
        for i, text in enumerate(texts):
            rows[i] = vector(text)
        norms = np.linalg.norm(rows, axis=1, keepdims=True)
        # 全未知词时保留零向量，匹配分数为零。
        return np.divide(rows, norms, out=rows, where=norms > 0)

    return encode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="下载缺少的基准权重及分词器")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    args = parser.parse_args()
    for model in _MODELS:
        print("已校验", _files(model, args.root, download=args.download))

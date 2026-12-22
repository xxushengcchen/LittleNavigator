"""从发行版导入语音模型。只读取模型和可选的旧版预录目录。"""
import argparse
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIRS = ("models/sense-voice", "models/tts")
LEGACY_DIRS = (
    "build/pack/Mandarin-CNTW-Xusheng_Chen",
    "build/assistant-extra",
    "build/assistant-telemetry",
)


def import_assets(source: Path, destination: Path = ROOT) -> None:
    source = source.resolve()
    # 先检查完整性，避免从错误的安装目录导入一半模型。
    for folder, names in (
        ("models/sense-voice", ("model.int8.onnx", "tokens.txt")),
        ("models/tts", ("encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt",
                        "vocos_24khz.onnx", "lexicon.txt", "prompt.wav", "prompt.txt",
                        "espeak-ng-data/phontab")),
    ):
        for name in names:
            path = source / folder / name
            if not path.is_file() or not path.stat().st_size:
                raise FileNotFoundError(f"模型文件缺失或为空：{path}")

    for name in MODEL_DIRS + LEGACY_DIRS:
        directory = source / name
        if not directory.is_dir():
            continue
        for file in directory.rglob("*"):
            if not file.is_file() or not file.resolve().is_relative_to(source):
                continue
            target = destination / file.relative_to(source)
            if file.resolve() != target.resolve():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(file, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="source", type=Path, required=True)
    args = parser.parse_args()
    import_assets(args.source)
    print("语音模型已导入。请运行两种音色的 --check 检查。")
    if not (ROOT / "models/tts/naiwa").is_dir():
        print("此版本没有 naiwa，补齐第二套音色的步骤见 DEVELOPMENT.md。")


if __name__ == "__main__":
    main()

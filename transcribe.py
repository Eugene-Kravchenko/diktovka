#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Расшифровка аудио/видео в текст через faster-whisper.

Использование:
    python transcribe.py "путь\к\файлу.m4a"
    python transcribe.py "файл.mp3" --model medium
    python transcribe.py "файл.mp4" --lang en

Результат кладётся рядом с исходным файлом: .txt и .srt
"""

import argparse
import sys
import time
from pathlib import Path

from faster_whisper import WhisperModel


def format_timestamp(seconds: float) -> str:
    """Секунды -> формат SRT: 00:01:23,456"""
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Расшифровка аудио в текст")
    parser.add_argument("audio", help="путь к аудио- или видеофайлу")
    parser.add_argument(
        "--model",
        default="small",
        help="tiny / base / small / medium / large-v3 (по умолчанию small)",
    )
    parser.add_argument("--lang", default="ru", help="язык записи (по умолчанию ru)")
    parser.add_argument(
        "--threads", type=int, default=4, help="ядер процессора (по умолчанию 4)"
    )
    args = parser.parse_args()

    src = Path(args.audio)
    if not src.exists():
        print(f"Файл не найден: {src}")
        return 1

    print(f"Файл:   {src.name}")
    print(f"Модель: {args.model} (int8, CPU)")
    print("Загружаю модель — при первом запуске она скачается...\n")

    model = WhisperModel(
        args.model, device="cpu", compute_type="int8", cpu_threads=args.threads
    )

    started = time.time()
    segments, info = model.transcribe(
        str(src),
        language=args.lang,
        beam_size=5,
        vad_filter=True,  # выкидывает тишину — заметно ускоряет
        vad_parameters={"min_silence_duration_ms": 500},
    )

    total = info.duration
    print(f"Длительность записи: {total / 60:.1f} мин\n")

    txt_lines, srt_lines = [], []
    for i, seg in enumerate(segments, start=1):
        text = seg.text.strip()
        txt_lines.append(text)
        srt_lines.append(
            f"{i}\n"
            f"{format_timestamp(seg.start)} --> {format_timestamp(seg.end)}\n"
            f"{text}\n"
        )
        # живой прогресс, чтобы видеть, что процесс идёт
        done = min(seg.end / total * 100, 100.0) if total else 0
        print(f"[{done:5.1f}%] {format_timestamp(seg.start)}  {text}")

    txt_path = src.with_suffix(".txt")
    srt_path = src.with_suffix(".srt")
    txt_path.write_text("\n".join(txt_lines), encoding="utf-8")
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")

    elapsed = time.time() - started
    print(f"\nГотово за {elapsed / 60:.1f} мин")
    print(f"  {txt_path}")
    print(f"  {srt_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Вписывает новый токен сервера в code.gs вместо заглушки.

Запуск:
    python tools/set_sync_token.py            # сгенерировать случайный токен
    python tools/set_sync_token.py <токен>    # вписать готовый

После этого напечатанный токен нужно добавить в GitHub:
Settings → Secrets and variables → Actions → SYNC_API_TOKEN.
"""
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODE = ROOT / "_сервер и данные таблицы" / "code.gs"
PLACEHOLDER = "REPLACE_WITH_NEW_ACCESS_TOKEN"


def main(argv):
    token = argv[1].strip() if len(argv) > 1 else secrets.token_hex(32)
    if not CODE.exists():
        print("Не найден файл:", CODE)
        return 1
    text = CODE.read_text(encoding="utf-8")
    if PLACEHOLDER not in text:
        print("Заглушки нет — похоже, токен уже вписан. Правьте code.gs вручную.")
        return 1
    CODE.write_text(text.replace(PLACEHOLDER, token, 1), encoding="utf-8")
    print("Новый токен записан в code.gs")
    print()
    print("TOKEN:", token)
    print()
    print("1) Замените файл в Apps Script и опубликуйте новую версию развёртывания.")
    print("2) GitHub → Settings → Secrets and variables → Actions → SYNC_API_TOKEN = TOKEN")
    print("3) Пересоберите релиз (Actions → последний запуск → Re-run all jobs).")
    print("4) Раздайте новые сборки, затем очистите ACCESS_TOKEN_PREVIOUS и задеплойте снова.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

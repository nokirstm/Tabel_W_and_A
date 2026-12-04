"""Обход бага buildozer: он ставит самый новый build-tools из `sdkmanager --list`,
включая превью (например, 38.0.0rc1), которого нет в стабильном канале.
Тогда установка падает, aidl не находится, и сборка APK ломается.

Скрипт правит установленный buildozer, чтобы превью-версии игнорировались.
Запускается в CI после `pip install buildozer`. Идемпотентен.
"""
import importlib.util
import pathlib
import sys

OLD = "latest_v_build_tools = sorted(available_v_build_tools)[-1]"
NEW = ("_stable_build_tools = [v for v in available_v_build_tools if not v.is_prerelease]\n"
       "        latest_v_build_tools = sorted(_stable_build_tools or available_v_build_tools)[-1]")


def target_path():
    spec = importlib.util.find_spec("buildozer")
    if spec is None or not spec.origin:
        return None
    return pathlib.Path(spec.origin).parent / "targets" / "android.py"


def main():
    path = target_path()
    if path is None or not path.exists():
        print("BUILDOZER PATCH: buildozer not found, skipped")
        return 0
    text = path.read_text(encoding="utf-8")
    if NEW in text:
        print("BUILDOZER PATCH: already applied")
        return 0
    if OLD not in text:
        print("BUILDOZER PATCH: WARNING pattern not found in %s" % path)
        return 0
    path.write_text(text.replace(OLD, NEW, 1), encoding="utf-8")
    print("BUILDOZER PATCH: applied to %s" % path)
    return 0


if __name__ == "__main__":
    sys.exit(main())

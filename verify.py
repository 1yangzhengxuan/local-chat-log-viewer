"""本地反馈闭环：改完任何代码先跑它。

依次检查：
1. 编译（compileall）
2. 静态约束：双百分号占位符、使用 app_log 却缺顶层 import、CI/pyproject 路径引用
3. 异常路径冒烟：日志格式化、session_recalls 缺失文件、无贴图 emoji、定位失败
4. 单元测试（unittest discover -s tests）

运行时的数据目录隔离到临时目录，不会在仓库旁生成 data/ 或 app.log。
"""
import ast
import contextlib
import glob
import io
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
FAILS = []
PASSES = []


def check(name, ok, detail=""):
    (PASSES if ok else FAILS).append(name)
    print(("PASS " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))


def py_files():
    for p in glob.glob(os.path.join(ROOT, "*.py")):
        if os.path.basename(p) != "verify.py":
            yield p
    for base in ("wechatauto", "tests"):
        for dp, dn, fs in os.walk(os.path.join(ROOT, base)):
            dn[:] = [d for d in dn if d != "__pycache__"]
            for f in fs:
                if f.endswith(".py"):
                    yield os.path.join(dp, f)


def top_level_imports(tree):
    names = set()
    for n in tree.body:
        if isinstance(n, ast.Import):
            for a in n.names:
                names.add(a.name.split(".")[0])
        elif isinstance(n, ast.ImportFrom) and n.module:
            names.add(n.module.split(".")[0])
    return names


def uses_attr(tree, obj, attr):
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and n.attr == attr:
            v = n.value
            if isinstance(v, ast.Name) and v.id == obj:
                return True
    return False


def static_checks():
    bad_pct = []
    missing_import = []
    # 拼接出检查目标，避免本文件自身出现该字面量触发守卫（同时也会被 tests 扫描）
    double_pct_s = "%" + "%s"
    for p in py_files():
        with open(p, encoding="utf-8") as f:
            src = f.read()
        if double_pct_s in src:
            bad_pct.append(os.path.relpath(p, ROOT))
        try:
            tree = ast.parse(src)
        except SyntaxError as e:
            check("syntax " + os.path.relpath(p, ROOT), False, str(e))
            continue
        if uses_attr(tree, "app_log", "log") and "app_log" not in top_level_imports(tree):
            missing_import.append(os.path.relpath(p, ROOT))
    check("no double-percent placeholders", not bad_pct, ", ".join(bad_pct))
    check("app_log imported at top level", not missing_import, ", ".join(missing_import))

    # CI 引用
    ci = os.path.join(ROOT, ".github", "workflows", "ci.yml")
    if os.path.isfile(ci):
        with open(ci, encoding="utf-8") as f:
            yml = f.read()
        invokes_verify = "python verify.py" in yml
        has_tests = os.path.isdir(os.path.join(ROOT, "tests"))
        check("ci invokes verify.py and tests dir exists", invokes_verify and has_tests,
              "verify step=%s tests dir=%s" % (invokes_verify, has_tests))

    # pyproject 引用（用 tomllib 解析，避免字符串切割的脆性）
    pp = os.path.join(ROOT, "pyproject.toml")
    if os.path.isfile(pp):
        try:
            import tomllib
            with open(pp, "rb") as f:
                data = tomllib.load(f)
            sett = data.get("tool", {}).get("setuptools", {})
            missing = []
            for m in sett.get("py-modules", []):
                if not os.path.isfile(os.path.join(ROOT, m + ".py")):
                    missing.append(m)
            for pkg in sett.get("packages", []):
                if not os.path.isdir(os.path.join(ROOT, pkg)):
                    missing.append(pkg)
            check("pyproject references exist", not missing, ", ".join(missing))
        except Exception as e:
            check("pyproject parse", False, repr(e))


def runtime_smoke():
    import logging
    import app_log
    import data_core
    import emoji_sprite
    import plain_export
    from row_model import MessageRow

    null = logging.NullHandler()
    app_log.log.addHandler(null)
    try:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            app_log.log.warning("smoke: 忽略异常 %s", ValueError("boom"))
        check("log formatting no Logging error",
              "Logging error" not in err.getvalue(), err.getvalue()[:120])

        check("session_recalls missing file ok",
              data_core.session_recalls("不存在的文件.md").get("ok") is False)

        old = emoji_sprite.SPRITE
        emoji_sprite.SPRITE = os.path.join(ROOT, "assets", "__missing__.png")
        emoji_sprite._sprite = None
        try:
            check("emoji missing sprite returns None", emoji_sprite.image("微笑", 24) is None)
        finally:
            emoji_sprite.SPRITE = old
            emoji_sprite._sprite = None

        row = MessageRow(ts="2099-01-01 00:00:00", sender="无", text="无")
        check("locate failure returns 0",
              plain_export.locate_message_line(["任意一行"], row) == 0)
    finally:
        app_log.log.removeHandler(null)


def main():
    tmp = tempfile.mkdtemp(prefix="chatlog_verify_")
    os.environ["CHATVIEW_DATA_DIR"] = tmp
    os.environ["CHATVIEW_LOG_DIR"] = tmp
    try:
        r = subprocess.run([PY, "-m", "compileall", "-q", "."], cwd=ROOT)
        check("compileall", r.returncode == 0)

        static_checks()
        try:
            runtime_smoke()
        except Exception as e:
            check("runtime smoke", False, repr(e))

        r = subprocess.run([PY, "-m", "unittest", "discover", "-s", "tests"],
                           cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        tail = "\n".join((r.stderr or "").splitlines()[-3:])
        check("unit tests", r.returncode == 0, tail.replace("\n", " | "))

        print("\n%d passed, %d failed" % (len(PASSES), len(FAILS)))
        return 1 if FAILS else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

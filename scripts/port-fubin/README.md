# 从 fubin0478/thinksmart-view 搬代码用的脚本

上游（GPL-3.0）的工具箱前后端是从它的大文件里按行号截出来的，截法记在这两个脚本里，上游更新后可以照着重做：

- `gen_toolbox.py`：`device/home/thinksmart-home.py` 的「学习工具箱」那一段 → `client/thinksmart_client/toolbox.py`
- `gen_tools_page.py`：`device/home/web/index.html` 的工具页、计算器和 `study_tools.*` → `client/web/v2/tools/`

脚本里写死了上游克隆的位置和行号（对应上游 2026-12-11 的 fae9d10）：先把上游克隆下来、核对行号再跑。

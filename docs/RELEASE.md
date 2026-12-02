# PhyAOS 发布指南

## 准备正式版本

1. 在 `main` 完成目标版本的独立验收。记录主线 CI 提交、需要实际环境的测试、仍有阻塞的验证和代码许可现状。采用新的项目许可须获仓库所有者明确授权。
2. 在 `phyaos/__init__.py` 更新 `__version__`。CLI 和构建元数据从它读取版本。把本次内容移入 `CHANGELOG.md` 中对应的正式版本，列出需独立安装的集成和实际验证范围。
3. 在干净的 `main` checkout 安装 Python 构建工具并执行 `python -m build`，从源码分发包构建 wheel。按 CI 的安装流程，在 checkout 外的新环境验证 CLI、研究示例和包内资源。记录 artifact 的 SHA-256。
4. 提交版本变化并推送 `main`。等该提交的必需 CI 全部通过，再为准确的提交创建 `v` 加包版本的 annotated tag。例如 `git tag -a v0.2.0 VERIFIED_SHA -m "PhyAOS v0.2.0"`，接着执行 `git push origin v0.2.0`。用 `git ls-remote --tags origin 'refs/tags/v0.2.0^{}'` 核对远端 Tag 解引用后的提交。
5. 以该 Tag 在 GitHub 创建 Release，正文采用 CHANGELOG，并附该提交产出的两个分发文件和 SHA-256。GitHub CLI 可使用 `gh release create TAG --verify-tag --draft --notes-file NOTES ARTIFACTS` 创建草稿，随后检查目标、文件和说明再发布。也可在 GitHub UI 执行相同步骤。当前发布流程面向 GitHub Releases。

可在支持的操作系统用 `python -m pip install PATH_TO_WHEEL` 安装 GitHub Release 的 wheel。运行完整离线复现实例时，可用 `python -m pip install "PATH_TO_WHEEL[all]"`。从 `main` 安装则见 [README](../README.md)。[PyPA 构建与分发](https://packaging.python.org/en/latest/tutorials/packaging-projects/) · [GitHub Releases](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)

## 许可核查

第一轮历史和第二轮基线均未找到仓库级 LICENSE 或包许可声明。项目许可和分发条款由仓库所有者决定。以下是直接运行、开发和构建依赖的上游许可记录。具体依赖制品及其随附说明应以实际安装的版本和平台为准。

| 依赖 | 上游许可证与来源 |
| --- | --- |
| PyYAML | MIT · [上游许可](https://github.com/yaml/pyyaml/blob/main/LICENSE) |
| ASE | LGPL-2.1-or-later · [上游许可](https://gitlab.com/ase/ase/-/blob/master/COPYING.LESSER) |
| NumPy | BSD-3-Clause · [上游许可](https://github.com/numpy/numpy/blob/main/LICENSE.txt) |
| SciPy | BSD-3-Clause · [上游许可](https://github.com/scipy/scipy/blob/main/LICENSE.txt) |
| SymPy | BSD-3-Clause · [上游许可](https://github.com/sympy/sympy/blob/master/LICENSE) |
| PySR | Apache-2.0 · [上游许可](https://github.com/MilesCranmer/PySR/blob/master/LICENSE) |
| jsonschema | MIT · [上游许可](https://github.com/python-jsonschema/jsonschema/blob/main/COPYING) |
| referencing | MIT · [上游许可](https://github.com/python-jsonschema/referencing/blob/main/COPYING) |
| MCP Python SDK | MIT · [上游许可](https://github.com/modelcontextprotocol/python-sdk/blob/main/LICENSE) |
| pypdf | BSD-3-Clause · [上游许可](https://github.com/py-pdf/pypdf/blob/main/LICENSE) |
| coverage.py | Apache-2.0 · [上游许可](https://github.com/coveragepy/coveragepy/blob/main/LICENSE.txt) |
| Ruff | MIT，部分组件适用各自附带的条款 · [上游许可](https://github.com/astral-sh/ruff/blob/main/LICENSE) |
| setuptools | MIT · [上游许可](https://github.com/pypa/setuptools/blob/main/LICENSE) |
| build | MIT · [上游许可](https://github.com/pypa/build/blob/main/LICENSE) |

二进制科学计算 wheel 可能另含平台相关库和随附许可。材料研究数据有独立的来源、使用条件和发布权限。其状态记录在 [开发记录](../PROJECT_STATE.md)。

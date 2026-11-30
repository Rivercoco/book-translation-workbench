# 书译工坊 · Book Translation Workbench

[English](README.md) · [Skill 指令](SKILL.md)

书译工坊是一套面向图书翻译的 Agent Skill 和 Python 命令行工具。你只需告诉 Agent 要翻译哪本书，也可以附上参考译本或术语表。默认由当前 Agent 会话翻译，脚本负责记录原文段落、应用审定术语、检查缺译和格式问题，并重建译本。

你可以先看试译，再决定是否继续翻译全书。同一份译稿可以导出纯译本、双语对照本或两种版本。正式导出的术语表可以带到同系列的下一卷继续使用。

**1.2 版**可以检索本地参考资料、在试阅中展示需要确认的术语及出处，并按专名区分正文译法与首见注释。跨会话续译和段落复核仍可用于这些项目。

**1.2.1 版**在提问时说明每项选择会怎样影响翻译或交付。如果提问同时提供独立翻译和并行翻译，当前代理独立翻译排在第一项。[提问说明与示例](references/user-interaction.md)

**1.2.2 版**在试阅里引导你检查语气、用词和术语，并把值得比较的句子和术语分别列成表。你可以按行挑选，也可以给出自己的写法。[试译审阅示例](references/sample-review.md)

**1.2.3 版**会在你确认试译后接着处理下一批，直到质检和导出。关键术语从全书筛选，并在独立表格里请你确认正文写法与首见标注。正式导出前，Agent 会复核重点疑点和已确认的漏译。新版也减少了正常意译触发的提示。

## 安装

书译工坊需要 Python 3.10 或更高版本，以及 lxml 5 或更高版本。进入仓库根目录或解压后的发布目录，运行以下命令准备 Python 环境并检查版本。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install "lxml>=5.0"
python scripts/bt.py --version
```

上面的激活命令适用于 macOS 和 Linux。Agent 调用脚本时也需要使用装有 lxml 的 Python。如果你希望直接使用 `bt` 命令，可以在该环境运行 `python -m pip install .`。

如果你使用 **Codex**，可以将完整目录放到 `~/.agents/skills/book-translation-workbench/`，供当前账户使用。你也可以把它放在目标仓库根目录下的 `.agents/skills/book-translation-workbench/`，供该仓库使用。安装后，你可以在 Skill 选择器中查看它，或者用 `$book-translation-workbench` 调用它。[Codex 的 Skill 加载位置](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)

如果你使用 **DeepSeek Harness（DSH）**，可以将完整目录放到 `<项目目录>/.dsh/skills/book-translation-workbench/`。其他 Agent 的安装位置以各自的文档为准。请将 `SKILL.md`、`scripts/`、`booktranslate/` 和 `references/` 保留在同一个 Skill 目录中，并确认 Agent 可以读取书稿和运行 Python。

## 开始翻译

请在能访问图书文件的会话中发起任务。例如，你可以在 Codex 中输入以下内容。

```text
请使用 $book-translation-workbench，把 ./novel.epub 翻译成简体中文。
请参考 ./previous-volume.epub 中的术语，并同时输出纯译本和双语对照本。
```

参考资料和成品版本都可以省略。你没有指定目标语言时，如果意图清楚，Skill 会沿用你的任务语言。如果任务说明或相关参考资料涉及多种语言，或者目标语言仍不明确，Skill 会请你确认。你没有指定成品版本时，Skill 也会询问你要纯译本、双语对照本，还是两种都要。

1. **检查原书。** 脚本检查阅读顺序，并报告缺失内容、纯图片页和需要修复的标记。
2. **审阅试译。** Skill 通常会选取四个连续段落，并提供 HTML 试阅和对应的样本术语表。试阅可以附上文风约定和俚语例句。你可以对照译文确认语气、关键术语和俚语译法，也可以明确要求跳过试译或试译后自动继续。
3. **从保存的进度续译。** 翻译中断后，你可以在新会话里把同一个项目目录交给 Agent。脚本会定位下一批未译段落，并带回文风约定、邻近原文与译稿、适用术语，以及译者已保存的相关章节笔记。
4. **复核并导出成品。** 你可以按段落查看翻译风险，或者回看受术语及文风变更影响的译文。脚本会检查缺译、格式占位符和锁定术语，再正式导出。覆盖报告会记录复核状态。默认情况下，成品、CSV 和 JSON 术语表以及覆盖报告都会保存在项目的 `out/` 目录。

## 术语与 EPUB 处理

- Skill 可以使用已有译本、双语版、系列参考书和术语表。它会区分专名的全称和简称，并记录译名依据。如果中文译本启用了首见注释，继承的格式会先列原文简称，再列原文全称。单个专名可以另行指定注释。例如 `联合国太空司令部（UNSC，United Nations Space Command）`。
- 如果原文和参考译本是同一作品的不同版本，脚本可以按章节和段落组尝试对齐，并列出无法匹配或需要人工核对的范围。[参考资料对齐](references/alignment.md)
- 脚本能处理 `&nbsp;` 等常见的 EPUB 实体问题，也会报告无法修复的标记和内容缺口。正式导出时，脚本会检查新生成的 EPUB 是否引入无效的内部链接或锚点。[EPUB 预检与 EPUBCheck](references/epub-preflight.md)
- 你可以用 `bt glossary reuse FILE` 将交付的 JSON 术语表导入目标语言相同的新项目。请对照新书复核条目后再锁定。[术语与译稿工作流](references/authored-drafts.md)

- 你可以检索参考资料中的多种写法。试阅可以列出关键术语的候选译法、出处和建议。用户要求联网查证时，Agent 可以查阅公开资料并登记出处。[术语查证和试阅复核](references/terminology-research.md)

## 直接使用命令行

你可以在仓库根目录执行下面的命令来新建项目、预检原书和查看进度。

```sh
python scripts/bt.py start ./novel.epub --project ./novel-translation --target zh-Hans --output-edition both
python scripts/bt.py preflight --project ./novel-translation
python scripts/bt.py status --project ./novel-translation --json
python scripts/bt.py resume --project ./novel-translation --json
python scripts/bt.py review list --project ./novel-translation --json
```

你可以查看[续译、试译确认与段落复核](references/editorial.md)的操作说明，并按[译稿导入流程](references/authored-drafts.md)提交人工或 Agent 翻译的段落。若你选择使用兼容 OpenAI Chat Completions 的接口，可参考[接口配置说明](references/setup.md)。脚本会把所选操作涉及的书稿片段发送给该接口。引导流程只提醒你保持服务额度充足。默认由当前 Agent 翻译，你无需另行提供翻译接口的密钥。

## 支持范围

书译工坊支持无 DRM 的 EPUB、TXT、Markdown 和单文件 HTML/XHTML，并按对应格式导出。每个项目使用一种目标语言，简体中文和繁体中文可以分别指定。PDF、扫描页 OCR 和 DRM 移除不在支持范围内。

段落完整性和格式检查适用于各语言。语言专项检查主要面向英译中。你可以在试译阶段对照原文，判断译文是否准确、自然。

## 测试与许可

你可以在仓库根目录运行 `python -m unittest discover -s tests -v`，执行离线回归测试。Mock 模式生成用于验证流程的测试译文。

项目采用 [MIT 许可证](LICENSE)。

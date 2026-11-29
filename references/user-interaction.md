# Reader questions and example wording

Use this guide when the reader has a decision to make. Explain the choice in
the language they use to talk to you, even when the book is being translated
into a different language. The examples below are written in Simplified
Chinese. Adapt titles, evidence, scope and choices to the real project.

## Rules for every question

- Start with the decision, one sentence of context, and the effect of each
  option. Tell the reader which option you recommend and why when the
  evidence supports a recommendation. Put the actual default or recommendation
  first. State what you will do if there is no answer.
- Put the differences in the **question text**, including when the interface
  supports no separate option descriptions. Use readable, distinct labels
  and a plain-text numbered list if needed. Keep one material decision per
  question. Put filenames, examples, or technical details after the short
  explanation so it remains readable on mobile and with a screen reader.
- Use words such as “两种版本” and “其他代理分章起草” before terms such as
  `both`, `subagent` or `--provider`. Allow a custom answer for language,
  wording and preferences; do not force a reader to pick an unsuitable label.
- Reuse what the reader already said and choices saved in the project. Resolve
  routine file matching, reversible processing and ordinary wording yourself.
  Ask only when the answer changes scope, language, a reader-facing result
  or an explicitly optional operation.
- Treat the user's submitted answer as the choice. A highlighted option,
  silence, skipping, or closing a question is never permission for delegation,
  external transmission, publication or trial approval. While approval is
  pending, do useful independent work, such as preflight or local checks.
  State specifically what is continuing. Ask for clarification if a reply
  leaves a required decision unresolved.

## Book, references and scope

When files or editions are uncertain, state what each file appears to be and
which choice changes what gets translated. For example:

> 我找到了《科尔协议》原书和一部中文合集。哪一份是你要翻译的书？选「原书」时，我会翻译《科尔协议》，并用中文合集核对译名。选「其他文件」时，请告诉我文件名。确认前，我可以先检查文件是否能正常打开。

When two files might be parallel editions, name the selected work or volume.
Explain that confirming them lets the skill match their passages as
terminology evidence. A related work can still provide background, and an
unreliable match remains a manual reference. Inspect contents before asking,
and accept the reader's previous explicit confirmation if it covers this pair.

> 这两份文件的书名相近，但卷次不同。它们是否是同一卷的原文和译本？选「是同一卷」时，我会尝试逐段对应并记录译名证据。选「是不同卷」时，我只把它作为系列参考。确认前，我会先比较目录。

## Target language

Use the request language when it and the relevant references point clearly
to one target language. Ask when the language rules in the Skill identify
ambiguity. Do not begin translation while the target is unresolved.

> 你的说明用了简体中文，参考译本用的是繁体中文。你希望译文用简体还是繁体？选择会影响试阅、正文和电子书的语言标记。你也可以回复其他语言。你回复前，我会先检查原书的阅读顺序。

## Output edition

If the reader has not chosen an edition, explain the three options once.
A missing answer is not a reason to halt unrelated work. Where asking is
unavailable, report the translation-only default.

> 你希望收到哪种版本？「纯译文」只显示译文，适合连续阅读。「双语对照」同时保留原文和译文，便于核对。「两种都要」会交付两个文件，两份文件共用同一份译稿。你可以稍后再决定，我先做原书检查。

## Trial and approval

Make a short trial and glossary by default. Offer the choices below when
they are relevant to the reader's request. Distinguish an automatic preview
from an explicit request to omit the trial.

> 你希望试译后怎样继续？「看完再继续」会先给你一段译文和术语表，等你确认再翻全书。「试译后自动继续」会展示试阅，然后直接续译。「跳过试译」会按现有约定开始翻译。默认会先给你试阅，等你确认。

When presenting a finished sample, link the sample and its glossary. In the
default review mode, guide the reader through the tone, wording, and terms
in the actual passage. Put only the meaningful decisions in two small
tables and apply [the guided review flow](sample-review.md). The reader can
confirm the whole current sample, name a row to change, or supply their own
wording. For example:

> 试阅和术语表已经准备好。请看看旁白和人物说话的语气是否合适、句子读起来是否自然，以及有没有想换写法的术语。你可以回复「按当前试阅继续」，也可以只指出要改的一句或一个词。我会先更新试阅，再请你确认是否续译。

## Translation team and external API

The default team is the current agent translating in batches. Book length
alone does not require a new question. Offer parallel drafting only when
supported and relevant to a reader request or a meaningful delivery
tradeoff. Put independent translation first. Keep this decision separate
from the choice of a translation service.

> 这本书有 76 章。你希望由当前代理分批翻译，还是请其他代理同时起草不同章节？「当前代理独立翻译」由我负责每一批的译文和审校，前后口吻更容易统一。「并行翻译」可以同时起草多个章节，可能更快。我会统一术语并复核跨章衔接。我建议独立翻译。你确认前，我只按当前代理路线处理已获授权的工作。

Use short labels such as “独立翻译（推荐）” and “并行起草” in this order.
If the interface has no option description, keep the comparison above in the
body. Do not promise a particular time or a quality improvement. If the
reader explicitly opts in, explain what chapters are delegated and use the
same approved glossary and style for drafting and consolidation. Give different
agents non-overlapping paragraph ranges. The current agent consolidates and
imports the reviewed drafts into the project.

Use the external API route only after the reader selects or requests it.
If a choice is still needed, identify the service and say which content will
be sent. Explain any difference between who drafts and who reviews.

> 你要继续由我翻译，还是使用你指定的翻译服务？前者由当前代理分批起稿。后者会向该服务发送本次翻译需要的书稿段落，我会检查返回译文。使用该服务时，请保持服务额度充足。你选择前，我会沿用当前代理路线处理已获授权的工作。

## Terminology and style

Show only conflicts that can change the reading experience. Give the term,
one short passage or a locator, and the difference each credible option
makes, including its source or why the source is still uncertain. Offer a
custom rendering as a free-text reply. Ask again only if a material conflict
remains. Clear ordinary wording can be settled in the trial.

> 这处对白用的是 ONI。参考译本保留过「ONI」，也用过「军情局」。「ONI」更接近原对白的简称，「军情局」让初次接触这个机构的读者更容易理解。你希望正文采用哪一种？你也可以给出自己的译法。确认后我会把决定写进本书的术语表。你回复前，我会把它保留为待定词。

For style feedback, ask about a concrete contrast in the excerpt (for
example, plain speech versus military formality), with an example of each.
Explain whether approval applies to the current excerpt or future chapters.

> 你希望这段下属向上级汇报的话采用哪种口吻？选「保留军官口吻」时，我会写成「长官，巡逻已经结束」。选「口语一些」时，可以写成「长官，我们巡逻完了」。这会影响本书后续同类对白。你也可以指出哪句先调整，我会在新版试阅中标出变化。

If reviewing an older passage after a change, say which paragraphs are
affected and preserve the prior draft until reviewed. If a reader asks how
much terminology to review, explain the available policies.

> 你希望审多少术语？「只看有争议的」会优先显示冲突和证据不足的译法。「逐项审」可以核对更多条目，但需要更多时间。「采用推荐译法」由我按现有证据处理，并列出仍需留意的词。我建议先看有争议的词。你还没选时，我会先整理候选和出处。

## Local evidence and optional web verification

Check supplied references first. If the reader asks what can be done about
a term with missing or conflicting evidence, explain both feasible routes.
External verification requires the reader to request or select it. Use
the shortest public search terms needed and name the source later.

> 本地参考没有给出一致的译名。你希望怎样查证？你可以选「用现有资料」，我会注明译法依据并把这处留在试阅里确认。你也可以选「查公开资料」，我会用专名和作品名检索出版方或系列资料，找到后附上出处。你选择前，我会继续核对手头的参考资料。

Optional advanced alignment methods should only be presented when pertinent.
Explain that ordinary paragraph matching can run locally, that a local
model has its own setup and resource requirements, and that remote
refinement sends only the necessary unresolved excerpts to the selected
service. Only offer modes the current host can run and follow their
existing prerequisites. If an optional route cannot run, explain the
available local method and any unresolved results in reader-facing terms.

> 原文和参考译本有几段对不上。你希望怎样核对？选「继续用本地对照」时，我会把无法确定的段落标出来。选「用指定服务补查」时，只有对不上的必要片段会发给你指定的服务。你选择前，我会先完成本地对照。

## Source problems and recoverable progress

Distinguish a known illustration from a page that might contain unreadable
text. Explain which content each option yields, and whether a full export
is currently possible. Identify the page or chapter rather than exposing
only an error code. Do not offer exporting a formally complete book while
the source check is blocked.

> 第 14 页只有一张图片，程序没有提取出文字。这页是插图，还是有需要翻译的正文？若你确认它是插图，我可以原样保留并继续。若上面是需要翻译的正文，请提供可以提取文字的版本。确认前，我可以检查其他章节。

If a source revision changes paragraph locations, report what still matches
and what needs review. Offer a separate project for the new edition when
needed. Preserve written work and verify paragraph identity before reuse.

> 新文件和已译版本的段落顺序不同。你希望继续翻译哪个版本？选「继续旧版」时，我会沿用当前进度。选「按新版翻译」时，我会创建另一个项目，只复用能核实的译段。你确认前，我会保留现有译稿。

## Sharing or publication

The finished book and its reusable glossary can be delivered locally.
Discuss scope and destination when the reader requests sharing or a pack.
Explain that a private pack may contain notes, evidence and aligned
excerpts, while a public glossary pack contains only the selected term
fields. The user should know what will be shared and with whom. Honour an
explicit instruction covering the exact operation and destination.

> 你要留作自己续译，还是发给其他读者？「私用项目包」可能含笔记、证据和对照片段。「公开术语包」只包含选定的术语字段。请说明分享对象或平台。我会先按你确定的范围准备文件。

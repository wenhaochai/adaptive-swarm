# 收尾说明：Adaptive Swarm 剩下的实验和网页更新（2026-10-13）

**结题（owner，2026-10-20）：按提交次数计，这里没有一种蜂群好过单个智能体，自适应蜂群（排程 E）也不例外；自适应蜂群没有显著好于标准蜂群@8，三篇相关工作都没有好过自适应蜂群。** 单智能体到 64 次提交只有 1 次运行（`e7_single_long_r1`，1.985×，复查 1.990×）；第 12 次提交之前另有 3 小时的单智能体运行支持。网页：网站 `pretrain-practice` 的 `exps/adaptive-swarm.html`（f45bfaa），合并到 `main` 等 owner 每周二批准。

**一句话：** 先跑完下面第 1 节的 13 次运行，结果推到 `results/e6-baselines`，再按第 3 节重新导出数据、给网页上的三个问题写结论，推到网站的 `pretrain-practice` 分支；合并到网站 `main` 要等 owner 批准。

- 实验设计和协议：`docs/E6_RELATED_BASELINES.md`（本说明不重复，以它为准）。
- 网页：网站仓库 `wenhaochai/wenhaochai.github.io`，分支 `pretrain-practice`，文件 `exps/adaptive-swarm.html`（实验页，不是博客）和 `assets/data/adaptive-swarm.js`。
- 数据导出脚本：本仓库 `figures/adaptive/export_site.py`。

## 1. 还没跑的实验

按顺序跑。每次 3 小时（单智能体除外），一次只跑一个，跑前确认机器空闲。

### 第一批：12 次（已排队）

| 运行名 | 做法 | 网页上的位置 |
|---|---|---|
| `e6_coral_r1 … r3` | 复现 CORAL：8 个智能体各一份隔离的代码，共享一个笔记目录 | 图 5 |
| `e6_forkflush_r1 … r3` | 复现 Fork-and-Flush：按论文的固定日程分叉、清空对话、留最好的分支 | 图 5 |
| `e6_sla_r1 … r3` | 复现 Stateless Language Agents：每次调用都从保存的研究状态重建上下文 | 图 5 |
| `e5_standard8_r2 … r4` | 标准蜂群@8 补跑，凑满 4 次 | 图 1、3、4、5、6（自动变成均值） |

三篇论文先查有没有公开代码；没有就按论文重写，在 `run_manifest.json` 写 `"impl": "reimplemented from the paper"`。偏离论文的地方（Fork-and-Flush 同时最多 4 个、SLA 用 8 个 worker）也写进 manifest。

### 第二批：1 次（第一批结束后立刻开）

| 运行名 | 做法 | 网页上的位置 |
|---|---|---|
| `e7_single_long_r1` | 单智能体，不设 3 小时上限，跑到 64 次提交为止（约 16 小时） | 图 6 |

E 的单点消融不跑（owner，2026-10-13）。

## 2. 每次运行交付什么

1. 和 E5 相同的 6 个文件：`export.json`、`run_manifest.json`、`verify.jsonl`、`best.patch`、`repo.git.tar.gz`、`transcripts.tar.gz`，放在 `results/<运行名>/`。
2. **在 `results/summary.json` 里加一条**（导出脚本只读这个列表）：至少有 `run_id`、`mode`、`budget_agents`。
3. 推到 `results/e6-baselines`。
4. 检查计时：原始版本测得比本次运行中位数慢 5% 以上的提交（机器被占用），要标出来，并用 `gt verify` 复查最好的几个版本。如果某次运行后段计时不可信，在 `export_site.py` 的 `CUT` 里写上截断到第几次提交，并在注释里写原因（参考 `e6_diamond_adaptive8_12h`）。

## 3. 更新网页

1. 在 vis 节点上（不要在登录节点）：
   ```
   git fetch origin
   nice -n 19 python3 figures/adaptive/export_site.py <网站仓库，切到 pretrain-practice>
   ```
   默认读 `origin/results/e6-baselines`。脚本打印每次运行的结果。
2. 不用手改图：
   - 已经出结果的运行会从 `pending` 里自动去掉，图 5、图 6 和实验记录表自动填上。
   - 标准蜂群@8 有多次运行后，各图的标准蜂群@8 自动变成均值。
3. 在 `exps/adaptive-swarm.html` 里把 `adaptive-swarm.js?v=` 后面的数字加 1。
4. 本地看页面（网站仓库根目录 `python3 -m http.server 8000`），中英文都看，手机宽度也看。
5. 给问题写结论。三个问题现在标着"检验中"：
   - `h-adaptive`：在运行中改变分组，能好过固定的蜂群吗？（看排程 E 和 4 次标准蜂群@8 的均值）
   - `h-related`：CORAL、Fork-and-Flush 和 Stateless Language Agents 在这个任务上表现如何？
   - `h-single`：单个智能体做到 64 次提交能走多远？

   每个有了结论的问题：标签 `hyp-tag test` 改成 `hyp-tag done`，文字改成 `Answered` / `已有结论`；标题下加中英文各一段 `<p class="hyp-answer">`，一到两句话，不写数字（照问题 1、2 的写法）。图 5、图 6 的图注最后一句"它将检验……"改成图里看到了什么。
6. 提交到网站的 `pretrain-practice` 分支并推送。**不要直接推 `main`**：合并到 `main` 要 owner 每周二批准。

## 4. 写网页时 owner 的规则

- **名字只用一种写法：** standard swarm@n / 标准蜂群@n，recursive swarm@n / 递归蜂群@n，pass@k，pass@4 × recursive swarm@2，排程 A–E；adaptive swarm / 自适应蜂群 指在运行中改变分组的这一类，A 到 E 一步步演化到 E，设置一节之后就用它指排程 E（owner 2026-10-19）；图 4 展示演化过程，五格仍写排程 A–E，CORAL、Fork-and-Flush、Stateless Language Agents。
- **不出现日志里的名字：** 运行名（`e6_coral_r1`）、Diamond v3、harness、timing lock、仓库名、分支名、路径都不上网页。模型名可以写。
- **图里不写 1×8 → 2×4 这类分组序列。**
- **不写罗列数字的段落：** 数字留在图里，正文和结论只说看到了什么。
- **图注：** 一张图只有标题和一段图注，没有副标题；图注里不写过程细节。
- **颜色：** 不用紫色；只用 Google GM2 的颜色。
- **结论的分寸：** 3 次运行之间相差约 0.16× 以内，不写"更好"。
- 不提"后面的排程带了任务知识"这件事。

## 5. 已知情况

- `e6_diamond_adaptive8_12h` 只画到第 81 次提交之前（`CUT`）：之后机器被占用，原始版本计时变慢，加速比虚高。
- `e3_single_r1` 用的是旧规则（一次提交可以有多个想法），网页不画它。
- 实验记录表只有"正式运行"一行合计；模板要求的"其他计算"一行没有数据，所以没写。
- 部分旧运行的 `budget_agents` 是空的；网页按设置推出智能体数，不影响显示。

# Libra Bot V3 Architecture Overview

## Project structure

```text
libra_bot_v3/
├─ src/                         # 主代码：真正执行 Libra 自动化流程
│  ├─ cli.py                    # 命令行入口，跑 case / 跑 stage；复合 case 时顺序调度多个 subrun
│  ├─ case_resolver.py          # 从 libra_cases.md 解析 case 输入；可解析单 run 或多 subrun case
│  ├─ config_loader.py          # 读取 playbook 配置
│  ├─ models.py                 # RunSpec / ResolvedCase / 结果结构等数据模型
│  └─ stages/
│     ├─ stage1_*.py            # 打开页面、登录态等
│     ├─ stage2_group_selection.py  # 选指标组
│     ├─ stage3_modal_entry.py      # 打开“多维分析”弹窗
│     ├─ stage4_dimension_setup.py  # 配维度、维度值
│     ├─ stage5_metric_selection.py # 选目标指标
│     └─ stage6_query_and_extract.py # 提交查询并从 DOM 提取实验组/变化幅度/显著性/绝对值
├─ tests/                       # 测试代码：校验主代码有没有读对、改坏没
│  └─ test_stage6_dom_regression.py # Stage 6 的回归测试；用历史 HTML fixture 回放，验证提取结果
├─ outputs/                     # 运行产物 / fixture / 调试证据
│  ├─ case1/
│  ├─ case2/
│  ├─ case3/
│  │  ├─ query_and_extract_result.json      # 该 case 一次运行后的结构化结果
│  │  ├─ stage6_query_and_extract_case3.html # 当时页面 HTML 快照，可作为测试 fixture
│  │  └─ *.png                            # 截图证据
│  └─ ...
├─ libra_cases.md               # case 输入定义：最小运行信息；单 run case 或同一 URL 下的多个顺序 subrun
├─ libra_playbook.json          # 运行配置中心；指标组、指标别名、维度别名、allowed values、group_id 等
├─ LIBRA_PLAYBOOK.md            # 方法论/规则文档；各 stage 应该怎么做，尤其 Stage 6 的 DOM 提取契约
└─ README.md                    # 项目说明与使用方式
```

## Data flow

```text
用户输入 case
   ↓
libra_cases.md
   ↓
case_resolver.py
   ↓
ResolvedCase（1 个或多个 RunSpec） + playbook配置
   ↓
单 subrun：直接进入 src/stages/stage1~6
或
多 subrun：CLI 顺序调度多个 RunSpec 到 stage6_query_and_extract.py
   ↓
outputs/case*/query_and_extract_result.json
   ↓
tests/test_stage6_dom_regression.py 用历史 HTML/结果做回归校验
```

## Responsibility split

```text
src/      = 真正执行代码
tests/    = 校验代码
outputs/  = 运行结果 + 快照证据 + 测试样本
```

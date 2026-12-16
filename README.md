# kernelagent

Linux 内核崩溃自动修复研究，采用 H0 基线和 P0 独立评审。Agent 根据崩溃报告和可选的 `repro.syz` 文本修改源码。实验模式依次生成候选补丁、独立评审、汇总结果。默认平均分 ≥ 9 为高质量候选。项目不运行复现程序或动态验证，评分不能证明缺陷已修复。

## 安装与配置

在 Linux 项目根目录执行，需 Python 3.11+。以下系统依赖命令适用于 Debian / Ubuntu。

```bash
sudo apt-get install bubblewrap git ripgrep bash python3 util-linux mawk
conda create -n kernelagent python=3.12 -y
conda activate kernelagent
python -m pip install -e .
```

## 模块边界

- `src/agent` 提供单次修复接口、CLI、默认提示词和运行工具。它可以独立使用，无需实验模块、评审配置或实验数据。
- `src/experiments` 调用 Agent 运行批次，负责评审、汇总和[离线分析](analysis/README.md)。实验版本、分组和评分规则只属于这一层。
- 实验命令入口为 `python -m experiments`。原始运行数据保存在 `experiments/`，分析标注与报告保存在 `analysis/`。

## 基线与配对修订

H7.2 支持普通修订、源码检查、单条历史、组合历史四组对照，配置依次为 `configs/e30_{a,b,c,d}.toml`。每组使用独立实验编号。已有本地实验存档的工作区可查看[新增 30 例与原 10 例回归](analysis/route1/exp30/README.md)和[复核说明](analysis/route1/exp30/reproduce.md)。

### 下一阶段的算法研究提示词

以实际补丁质量为先，着重从算法角度提升三个方面。
1. 源码检查。根据草稿操作和源码依赖识别遗漏，利用反例减少误报。
2. 历史经验提取。从历史变更中自动提炼适用前提、关键操作和配套步骤，归一化去重并核验来源。
3. 历史经验准确使用。改进检索、适用性判断、排序、互补组合与保守回退，减少误用。

将专家判断转化为可复用的本地算法。每个方向都要实现改进，用同一批材料对比改进前后，说明对实际补丁的贡献、失败和成本。评估前一次给足必要的源码依据和反例，不增加模型追问。允许对现有开发集充分过拟合，官方答案和评分不得进入修订输入。

### 本地运行

任务书、原始实验、数据集和回滚快照保存在本地工作区。从项目根目录执行。已安装项目时可省略 `PYTHONPATH=src`。模型接口与凭据从本机环境或 `.env` 读取。下一轮研究说明见 [NEXT_SESSION.md](NEXT_SESSION.md)。

`experiments/batch` 是冻结的 H0 基线。每个新实验使用独立 ID。与 H0 对照时使用 `--inputs-from batch` 对齐任务输入和目标提交。普通修订配置 `configs/plain_revision.toml` 读取已有草稿，只能编辑原稿涉及的文件。H0 默认配置直接生成补丁。

```bash
export PYTHONPATH=src
python -m unittest discover -s src/experiments -t src

# 使用同一实验 ID 从 Debug 5 例扩展到 Dev 20 例
python -m experiments run plain_dev --config configs/plain_revision.toml --inputs-from batch --split debug --jobs 4
python -m experiments run plain_dev --config configs/plain_revision.toml --inputs-from batch --split dev --jobs 4
python -m experiments compare batch plain_dev --split dev
```

同一实验重跑会跳过已有结果。提示词、模型参数或输入来源变化后使用新 ID。实验只向生成端提供任务输入及当前模式允许的材料。分组标签、上游修复和评分保留在评测端。分组与来源见 [datasets/statistics.md](datasets/statistics.md)。

## P0 评审

评审使用 `gpt-6.1-sol` 和 `medium`。运行前校验接口地址指纹、配置及提示词，收到结果后核验响应参数与搜索工具。[评审参数锁](configs/reviewer.lock.json)

相同案例、目标提交、参考链接、补丁、评审消息及评审配置复用首次完整评分。缓存位于 `experiments/.review_cache/`。单独复评会追加回执，更新指定实验的汇总。稳定性实验在单独目录下进行三轮独立评审。

```bash
python -m experiments seed-cache batch
python -m experiments review plain_dev --config configs/plain_revision.toml --fresh --split debug
python -m experiments summary plain_dev
python -m experiments.stability p0 --source batch --jobs 4
python -m experiments.analysis.stability experiments/.stability/p0 analysis/stability/p0
```

## 独立修复

`python -m agent` 与 `kernelagent` 等价，只输出补丁，不调用评审。支持唯一 ID 前缀。默认使用包内提示词及环境变量。若此前自定义过 H0 配置，请显式传入 `--config configs/h0.toml`。

```bash
python -m agent --case f1d54f48 > candidate.patch

# 手动输入，先设置 SHA 为完整目标提交。--repro 和 --prompt 可省略
kernelagent --repository work/cache/linux.git --target "$SHA" --report crash.report \
  --repro repro.syz --prompt prompts/repair_agent.txt --config configs/h0.toml > candidate.patch

# 查看帮助
python -m agent --help
python -m experiments --help
```

## 目录

```text
kernelagent/
├── src/
│   ├── agent/              # 独立修复、模型、工具与沙箱
│   └── experiments/        # 调度、评审、统计与离线分析
├── analysis/               # 标注、报告和分析文档
├── prompts/                # repair_agent.txt、reviewer.txt
├── configs/h0.toml
├── KBenchSYZ/              # Case 元数据
├── work/cache/
│   ├── linux.git/          # 共享源码仓库
│   └── downloads/          # 报告与复现文本缓存
├── experiments/<实验名>/    # 运行后生成
│   ├── summary.json
│   ├── summary.csv
│   └── cases/<Case ID>/    # candidate.patch、轨迹、用量与历次评审
├── pyproject.toml
└── README.md
```

## 沙箱目录结构

Agent 调用 `exec` 时，默认工作目录为 `/workspace/linux`。同一 Case 的多次调用共享源码目录，每次调用都会创建独立的 `/tmp`。

```text
/
├── workspace/
│   └── linux/          # 当前 Case 的内核源码，可读写
├── tools/
│   ├── git             # Git 历史查询客户端
│   ├── history.sock    # 连接当前 Case 的历史查询服务
│   ├── awk             # 宿主机提供时挂载
│   └── rg              # 宿主机提供时挂载
├── usr/                # 以下子目录在宿主机存在时只读挂载
│   ├── bin/
│   ├── lib/
│   ├── lib64/
│   └── share/
├── bin -> usr/bin
├── lib -> usr/lib
├── lib64 -> usr/lib64
├── tmp/                # 临时文件目录，也是 $HOME
├── proc/               # 沙箱进程信息
└── dev/                # 沙箱设备文件
```

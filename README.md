# kernelagent

Linux 内核崩溃自动修复研究的 H0 基线。Agent 根据崩溃报告和可选的 `repro.syz` 文本修改源码。实验模式依次生成候选补丁、独立评审、汇总结果。默认平均分 ≥ 9 为高质量候选。项目不运行复现程序或动态验证，评分不能证明缺陷已修复。

## 安装与配置

在 Linux 项目根目录执行，需 Python 3.11+。以下系统依赖命令适用于 Debian / Ubuntu。

```bash
sudo apt-get install bubblewrap git ripgrep bash python3 util-linux mawk
conda create -n kernelagent python=3.12 -y
conda activate kernelagent
python -m pip install -e .
```

## 完整实验

终端实时显示 Case 进度、模型请求、工具调用、耗时和评审分数。进度写入标准错误流，汇总只保存到实验目录的 summary.json 和 summary.csv。

实验模式使用完整 Case ID。首次运行建议只执行第一条。

```bash
# 单例，自动评审并汇总
python -m experiments run h0_test --case f1d54f488af5e3967ea8e664e514cb1c2820db45

# 多例或全量
python -m experiments run pair --case f1d54f488af5e3967ea8e664e514cb1c2820db45 f0ec9a394925aafbdf13d0a7e6af4cff860f0ed6
python -m experiments run batch

# 重评已有补丁，省略 --case 时重评该实验全部候选
python -m experiments review h0_test --case f1d54f488af5e3967ea8e664e514cb1c2820db45
python -m experiments review h0_test

# 仅重新汇总，离线执行
python -m experiments summary h0_test
```

重复同一条 `run` 命令可续跑，已有生成结果的 Case 会跳过生成。重生成请换实验名。各命令可追加 `--config configs/h0.toml`。

## 独立修复

`python -m agent` 与 `kernelagent` 等价，只输出补丁，不调用评审。支持唯一 ID 前缀。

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
│   └── experiments/        # 调度、评审、统计
├── tests/                  # 离线补丁工具测试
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

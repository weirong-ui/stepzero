# stepzero

[![self-test](https://github.com/weirong-ui/stepzero/actions/workflows/self-test.yml/badge.svg)](https://github.com/weirong-ui/stepzero/actions/workflows/self-test.yml)
[![Marketplace](https://img.shields.io/badge/Marketplace-StepZero%20README%20Reference%20Checker-blue?logo=github)](https://github.com/marketplace/actions/stepzero-readme-reference-checker)

检查 README 里照着敲的第一步是不是已经失效。装成 GitHub Action 之后，每个 PR 自动跑一次，只在发现问题时在对应行上说一句。扫的是你自己的仓库文件，脚本本身不联网，不读仓库外的东西。

规则从 kubestasis 的踩坑记录里切出来的。那个项目遇到过几次访客侧的问题：文档让人跑 `make build`，仓库里其实没有 Makefile；`kubectl apply -f` 指向的文件已经挪走；报告写 144 个用例，实际 `go test` 是 149。这些改动提交时 CI 全绿，因为 CI 从来不读 README。

## 装进你的仓库

新建 `.github/workflows/stepzero.yml`：

```yaml
name: stepzero
on: [pull_request]
jobs:
  readme:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: weirong-ui/stepzero@v1
```

PR 上默认只报本次改动新增行的问题，历史遗留不会一次全冒出来。想扫全仓库，设 `changed-only: 'false'`。默认只有 error 会让这步失败，warning 只提示。

## 报错长什么样

下面是一次真实 PR 上跑出来的结果。那个 PR 故意在 README 里写了一行指向不存在文件的命令，stepzero 在对应行标了出来。

![stepzero 在 PR 上标出的 annotation](docs/annotation.png)

截图里还有一条 Node.js 20 的提示，来自 `actions/checkout`，跟 stepzero 无关。

对应的原始输出长这样，是 `examples/broken` 真实跑出来的 `--format github`，不是示意图。GitHub Actions 收到这种格式就会在 PR 对应行上标 annotation。

```text
::error file=README.md,line=6,title=stepzero/no-makefile::用了 make，但仓库里没有 Makefile README 让人跑 `make build`，仓库根目录找不到 Makefile。 改法：补 Makefile，或者把命令换成实际能跑的那条。
::error file=README.md,line=7,title=stepzero/missing-path::代码块里引用的路径不存在 写了 `configs/app.yaml`，在仓库里找不到。 改法：改掉路径，或者把文件补回来。
::error file=README.md,line=8,title=stepzero/missing-path::代码块里引用的路径不存在 写了 `deploy/operator.yaml`，在仓库里找不到。 改法：改掉路径，或者把文件补回来。
::warning file=README.md,line=10,title=stepzero/placeholder::代码块里还有占位符 `TOKEN=<YOUR_TOKEN>` 看起来是模板里没替换干净的内容。 改法：换成真实值，或在这行加 .stepzeroignore。
::warning file=README.md,line=13,title=stepzero/number-mismatch::同一个指标写了不同的数字 cases 出现 144、149。README.md:13 写 149；docs/guide.md:3 写 144 改法：确认哪个是当前的，把其余的改掉。
::notice::stepzero 扫了 2 个文档，3 处错误，2 处留意
```

自己复现：`python stepzero.py examples/broken --format github --fail-on never`。


## 它查什么

四条规则，都能单独关掉。

`missing-path`：代码块里引用的仓库内文件或目录找不到。比如文档写 `kubectl apply -f deploy/operator.yaml`，而 `deploy/` 早改名叫 `manifests/`。URL、镜像 tag、容器内挂载路径、`./...`、命令的输出文件会跳过。

`no-makefile`：文档让人跑 make，仓库根目录却没有 Makefile。

`placeholder`：代码块里还留着 `<YOUR_TOKEN>`、`CHANGE_ME`、`path/to/` 这类模板内容。

`number-mismatch`：同一个指标在多个文档里写了不同数字。比如 README 和 docs 里的用例数对不上，会标出来，但不会替你决定哪个对。这条是 warning，默认不挡 CI。

## 本地跑

```bash
python stepzero.py . --format text
python stepzero.py . --format github --fail-on error
python stepzero.py . --format json --fail-on never
python stepzero.py --list-rules
```

`--format github` 输出 GitHub Actions 认识的 annotation，`--format json` 给别的工具接。退出码由 `--fail-on` 决定，`error` 只看 error，`warning` 有提示就挂，`never` 恒为 0。

只查改动行可以喂一份 diff 给脚本：

```bash
git diff --unified=0 main...HEAD -- '*.md' > /tmp/pr.diff
python stepzero.py . --diff-file /tmp/pr.diff --format text
python stepzero.py . --pr-files /tmp/pr-files.json --format text
python stepzero.py . --changed-lines /tmp/lines.json --format text
```

`--pr-files` 吃 GitHub `pulls/{n}/files` 的响应，`--changed-lines` 吃 `{"README.md": [3, 8]}` 这种 JSON。三种能同时给，行号取并集。改动行之外的问题不会消失，会在汇总里写成「另有 N 处历史问题未报」。

## 配置

`.stepzeroignore` 放在仓库根，每行一个路径 glob，也可以写 `rule:规则名` 关掉整条规则。

```
# 示例目录是故意写坏的
examples/**
```

Action 有四个输入：

| 输入 | 默认 | 说明 |
| --- | --- | --- |
| `files` | `README*.md CONTRIBUTING*.md docs/**/*.md` | 空格分隔的 Markdown glob |
| `fail-on` | `error` | `error` / `warning` / `never` |
| `disable` | 空 | 逗号分隔的规则名 |
| `changed-only` | `true` | PR 上只报本次新增行，取不到 diff 或不属 PR 事件就退回全量 |

只查部分文档可以这么写：

```yaml
- uses: weirong-ui/stepzero@v1
  with:
    files: 'README.md docs/**/*.md'
    disable: 'number-mismatch'
    changed-only: 'false'
```

`changed-only` 开启时，Action 用 GitHub 自带的 token 读本次 PR 的文件列表，不需要你改 checkout 配置，也不需要额外开权限。单页最多取 100 个文件，超过这个数的 PR 会漏掉后面的文档，这种情况设 `changed-only: 'false'` 扫全量。

## 边界

它不执行任何命令，只做静态检查。构建时才生成的文件、运行时下载的东西、镜像里的路径，都会被当成不存在。这些行加进 `.stepzeroignore` 就好。

默认只扫标了 shell 语言的 Markdown 代码块，bash、sh、console、powershell 这些。没标语言的块默认跳过，要一起扫加 `--all-blocks`，误报会变多。

数字那条是启发式。同一行里出现两个值会当成「3 个节点起步、最多 5 个节点」这类范围跳过，跨行、跨文件的口径不一致还是会报。它只是 warning，能关掉。

README 写得对不对它管不了，它只管里面引用的文件还在不在、数字有没有互相打架。

## 发布到 GitHub Marketplace

已经上架：[StepZero README Reference Checker](https://github.com/marketplace/actions/stepzero-readme-reference-checker)。release 是 `v1`，分类选的 `Code review` 和 `Utilities`。

发布页的校验卡过两处。`name` 不能和已有的 action、用户或组织重名，仓库叫 stepzero，但 GitHub 上已经有个叫 stepzero 的用户，所以显示名改成 `StepZero README Reference Checker`。`description` 上限 125 字符，超了会直接挡住，现在这版是 120。

Marketplace 页面用的是 `action.yml` 里的 `name`、`description` 和发布时选的分类，关键词放在 description 里才搜得到。发布要求公开仓库、根目录只有一个 `action.yml`，符合就立即上架，GitHub 不审核。第一次发布要接受 GitHub Marketplace Developer Agreement，提交 release 时还会要求账号二次验证。

第三方 action 页面底部会有 GitHub 的免责声明，说它未经 GitHub 认证，这是所有社区 action 都有的，不影响使用。

## 开发

```bash
python -m unittest discover -s tests -v
python stepzero.py examples/broken --format text --fail-on never
python stepzero.py examples/clean --format text
```

`examples/broken` 是故意写坏的，四条规则各会命中一次；`examples/clean` 应该一条都不报。

Python 3.9+，只用标准库。许可 Apache 2.0。

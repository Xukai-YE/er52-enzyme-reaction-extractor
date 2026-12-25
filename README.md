# ER52 · 酶反应文献提取

**ER52.1c+review.4** · Python 3.11 · [MIT](LICENSE) · [English guide](docs/usage.md)

ER52 extracts reported enzyme reactions from a paper and its supporting information.
It keeps source addresses, requests at most one focused follow-up and records unresolved evidence.
The included example runs offline with synthetic inputs and saved responses.

把一篇论文正文和补充材料（SI）放入同一份清单。程序先在本地索引正文、表格和图像，按相关性和覆盖范围挑选证据。阅读器返回带出处的观察记录后，只有可定位且能提供新证据的缺口才会触发一次补读。结果保留来源、冲突、替换关系和未决项，供人工核对。

## 先跑一个离线示例

在 Windows 和 Python 3.11 的干净虚拟环境中验证。无需 GPU。下载 ZIP 后解压，或执行下面的命令。

```sh
git clone https://github.com/Xukai-YE/er52-enzyme-reaction-extractor.git
cd er52-enzyme-reaction-extractor
python -m venv .venv
```

PowerShell 运行 `.\.venv\Scripts\Activate.ps1`，Bash 运行 `source .venv/bin/activate`。然后在仓库根目录执行。

```sh
python -m pip install -r requirements.txt
python run.py status
python run.py demo --out runs/demo
```

出现 `Verified synthetic delivery` 即表示离线流程跑通。打开 [示例生成代码](examples/demo.py) 可以查看全部合成输入。演示会生成一份 PDF、一份 TSV 附表和预存答卷，不需要账号。安装依赖后演示全程离线。

| 查看内容 | 在本地打开 |
| --- | --- |
| 输入清单与演示答卷 | `runs/demo/article.json` 和 `runs/demo/answers.json` |
| SI 筛选记录 | `runs/demo/run/view1/base/retrieval.json` |
| 实际提供给阅读器的内容 | `runs/demo/run/view1/request.txt` 和 `packet.json` 中列出的图片 |
| 提取结果 | `runs/demo/run/result/delivery.json`，其中 `active` 应有一条产物为 `Y` 的合成记录 |

每次运行使用新目录，避免覆盖旧结果。重新运行示例时可改用 `runs/demo2`。

## 换成自己的论文

在 `private/` 下放入有权处理的原始文件，将以下内容保存为 UTF-8 的 `private/article.json`。路径相对于清单文件。没有补充材料时删去第二个文件条目。

```json
{
  "uid": "paper-001",
  "topic": "enzymatic",
  "files": [
    {"role": "MAIN_PDF", "path": "article.pdf"},
    {"role": "SUPPORTING", "path": "support.xlsx"}
  ]
}
```

先离线预览，检查 `runs/preview/receipt.json`、`request.txt` 和图片清单。此步骤无需模型。

```sh
python run.py prepare --input private/article.json --out runs/preview
```

完成提取可选以下任一方式。

* **已有答卷**。提供与这篇论文及阅读请求对应的一至两份答卷，保存为 JSON 数组。可用示例文件练习。

  ```sh
  python run.py extract --input runs/demo/article.json --answers runs/demo/answers.json --out runs/replay
  ```

* **调用自己的模型**。按[阅读器设置](docs/usage.md#reader)配置 `ER52_CHAT_URL`、`ER52_MODEL` 和服务需要的 `ER52_API_KEY`。下面的命令会向指定服务发送入选文本和图片，可能产生费用。请先确认数据授权。默认没有配置服务或内置账号。

  ```sh
  python run.py extract --input private/article.json --reader examples/http_reader.py --out runs/reading
  ```

查看输出目录中的 `run.json` 了解本次状态。`result/delivery.json` 保存带出处的结果。`pending` 表示仍缺补读答卷，`scope_only` 表示终止提取。`assembled` 只表示组装完成，使用前仍需核查证据。请将 `private/` 和 `runs/` 留在本地，运行目录可能含有原文、图片和本机路径。

## 验证与扩展

```sh
python run.py test
python tests/integration.py runs/check
```

集成测试在本机启动临时 HTTP 模拟服务，覆盖成功、失败不重试、定向补读、独立 Agent 工具和匿名核对。未连接真实模型服务。更多用法见[答卷与证据](docs/usage.md#answers)、[独立 Agent 与评估](docs/usage.md#agent-and-evaluation)、[运行限制](docs/usage.md#limits)。

## 许可与范围

本仓库原创代码使用 [MIT 许可证](LICENSE)。第三方依赖保留各自许可，特别请核对 [PyMuPDF](https://pypi.org/project/PyMuPDF/1.26.5/) 的 AGPL 或商业授权条款。仓库不含真实论文、人工标注或模型权重。请仅用于非敏感的已发表文献事实整理。

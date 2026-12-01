# 对应源码与第三方构建材料

本仓库包含工作台、学生服务和讲义的可修改源码；没有打包应用的编译制品、Python 运行时、系统工具或私有数据。Python 服务直接从这些文件运行，具体启动方法见[项目首页](../README.md)。保留[上游署名](../ATTRIBUTION.zh-CN.md)、[修改与日期](../MODIFICATIONS.md)和 [AGPLv3](../LICENSE)。

## 两项未修改的浏览器依赖

- **KaTeX 0.19.1**：偏好形式源码、构建脚本和依赖声明见[锁定的 KaTeX 提交](https://github.com/KaTeX/KaTeX/tree/8000fbd4e29cca2c0cb1e88b745af3ed2f436b66)；[官方 npm 归档](https://registry.npmjs.org/katex/-/katex-0.19.1.tgz)也含 `package/src/`。上游许可证及嵌入的字形素材归属见[第三方清单](THIRD-PARTY-ASSETS.md)。
- **DOMPurify 3.5.0**：偏好形式源码、构建脚本和依赖声明见[锁定的 DOMPurify 提交](https://github.com/cure53/DOMPurify/tree/dbed59119d6761e4fc321a4173355f77b2ee29db)；[官方 npm 归档](https://registry.npmjs.org/dompurify/-/dompurify-3.5.0.tgz)的浏览器构建与此处随附字节相同。内嵌 Babel 辅助代码另见[第三方清单](THIRD-PARTY-ASSETS.md)。

可取对应上游完整源码目录，按该提交自身提供的构建、包管理与锁定文件复现。此项目不重新压缩这些依赖，不能把重新构建得到的任意字节当成归档原件。恢复原件时以[资产锁](asset-lock.json)为准：下载指定归档，检查完整 SHA-512 SRI，只取其中指定成员，按大小与 SHA-256 再比对。`python3 -I -B tests/smoke_release.py` 检查当前检出的副本，不需要联网。媒体和字体不随项目应用源码分发。

## 分发或自行搭建时

- 对外分发本仓库或修改版，应同时保留适用的许可与归属；如另做安装包或分发构建产物，请按适用的协议同时提供与该版本匹配的对应源码和实际构建脚本。不要用一个会漂移的源码默认分支替代发布版本。
- 如果未来将修改版部署成远程可访问的服务，应在用户实际使用的界面显著提供免费取得该运行版本对应源码的方式；只给上游仓库地址不能代表已提供你的修改。这一版没有对公网托管配置；不以此文件代替真实部署的源码提供措施。

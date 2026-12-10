# weread-mac-to-epub

微信读书（iPad 版运行于 Apple Silicon Mac）本地缓存离线提取工具：解密 `WR721` 容器，导出 Markdown + 本地图片，可在此基础上扩展 EPUB。

> 微信读书的缓存书籍以 `WR721` 容器加密。本项目通过静态逆向还原了完整算法（见 [docs/wr721-algorithm.md](docs/wr721-algorithm.md)），并提供纯离线提取程序。

## 特性

- **运行期零网络**：纯 Python 标准库实现；进程内审计守卫（`sys.addaudithook`）拦截一切 socket 事件（fail-closed）；可选 `sandbox-exec` 进程级断网启动（不影响系统上网）
- **产物零链接**：正文与图片引用中的网络地址全部移除；图片一律替换为本地相对路径（缓存未命中仅留占位，绝不联网补取）
- **桌面面板（Tkinter）**：书库列表、逐书监听开关、逐书输出目录
- **增量提取**：监听书籍缓存目录变化，新章节落地自动增量更新
- **EPUB 导出**：Markdown → EPUB3（目录/章节/本地图片内嵌，产物零链接；支持单本与批量）
- **装饰图过滤**：「注」角标（note.png）在提取与 EPUB 导出时自动跳过；存量可用 `--clean-notes` 清理
- **多密钥兼容**：同书新旧密钥并存时逐文件派生（密钥轮换已处理）

## 目录结构

```
app/                    # 桌面程序（零第三方依赖）
  weread_app/           # crypto / guard / locator / store / extractor / watcher / ui
  run_sandboxed.sh      # sandbox-exec (deny network*) 启动壳（可选）
docs/
  wr721-algorithm.md    # 算法定稿：容器格式、三层密钥体系、二进制证据、逆向方法论
  cache-findings.md     # 本地缓存与加密勘察记录
tools/
  extract_books.py      # 无界面批量提取 CLI
```

## 快速开始

要求：Python 3.10+。命令行功能用系统自带 python3 即可；**桌面面板需要 Tk ≥ 8.6**（macOS 14/15 自带的 Tk 8.5 存在窗口无法显示的兼容问题），推荐先执行 `brew install python-tk@3.14`，`./run.sh` 会自动选用可用的解释器。

```bash
cd app

# 自检：AES 向量 / 网络守卫 / 真实文件解密抽查
python3 -m weread_app.main --selftest

# 把已导出的书全部转成 EPUB（在原目录就地生成，自动跳过已是最新的）
python3 -m weread_app.main --epub-all [导出根目录]

# 单个 Markdown 转 EPUB
python3 -m weread_app.main --md-to-epub <book.md>

# 清理已导出 Markdown 中的「注」角标引用（并删除对应图片）
python3 -m weread_app.main --clean-notes [导出根目录]

# 打开桌面面板（自动选择带可用 Tk 的 Python）
./run.sh

# （可选）以进程级断网沙箱启动，只会禁止该进程联网，系统网络不受影响
./run_sandboxed.sh
```

默认输出目录 `~/Documents/WereadLibrary`；面板中可为每本书单独指定输出目录、开启/停止监听。
面板同时提供「导出 EPUB / 全部导出 EPUB」按钮，EPUB 与 Markdown 一起生成在各书目录中。

## 算法摘要

```
encryptKey（24 字符 base64，文件头内嵌，书级）
  → base64 解码 16B 信封密文
vid（数字用户 ID）十进制串循环填充 32B → 前 16B key / 后 16B IV
  → AES-128-CBC 解出密码（PKCS7）
密码循环填充 16B（normalizeKey 规则）
  → AES-128-CBC 零 IV 解密 file[32:]，PKCS7
  → 明文 XHTML / JPEG
```

细节、二进制证据（函数地址与调用链）与逆向方法论见 `docs/wr721-algorithm.md`。

## 免责声明

本项目仅供个人学习、安全技术研究与**自有数据**的本地备份使用。请勿传播解密内容或用于任何商业用途；请遵守微信读书用户协议与著作权法律法规。

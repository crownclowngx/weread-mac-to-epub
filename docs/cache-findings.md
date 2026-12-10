# 微信读书本地缓存勘察记录

> 状态：勘察完成；`WR721` 算法已还原并验证。**最终算法、二进制证据与提取方法论见 [wr721-algorithm.md](wr721-algorithm.md)。**

## 目录

1. [环境与范围](#1-环境与范围)
2. [数据根目录](#2-数据根目录)
3. [书籍目录结构](#3-书籍目录结构)
4. [SQLite 数据库](#4-sqlite-数据库)
5. [WR721 加密分析](#5-wr721-加密分析)
6. [已排除的算法假设（历史记录）](#6-已排除的算法假设历史记录)
7. [社区研究对比](#7-社区研究对比)
8. [动态分析可行性](#8-动态分析可行性)
9. [结论](#9-结论)

## 1. 环境与范围

| 项 | 值 |
|---|---|
| 客户端 | 微信读书 v10.x，iPad 应用经 Transporter 包装运行于 Apple Silicon Mac（UIKit 原生渲染） |
| 容器标识 | `com.tencent.weread` |
| 数据规模 | 容器约 1.0 GB（含正文、图片缓存、TTS 音频、数据库） |
| 勘察方式 | 只读文件访问 + 主二进制静态分析；**不修改 App、不联网** |

## 2. 数据根目录

```
~/Library/Containers/<容器UUID>/Data/
```

- 容器 UUID 由系统生成，**每次重装可能变化**，程序中应自动发现（按 `Documents/WeReadDB_*.db`
  与 `Library/<vid>/Books` 并存的特征扫描），不要硬编码。
- `<vid>` 为纯数字用户 ID，体现在目录名 `Library/<vid>/`、库文件名
  `WeReadDB_<vid>.db`、LevelDB 目录后缀等。

## 3. 书籍目录结构

`Data/Library/<vid>/Books/<bookId>/`：

| 子路径 | 内容 | 状态 |
|---|---|---|
| `Text/*.xhtml` | 正文（按章节/页拆分；两种命名：`page_N_split_M.xhtml` 与 `SectionXX_YYYY.xhtml`） | **WR721 加密** |
| `com.hackemist.SDWebImageCache.cachedImages/*` | 书中插图 | **明文** JPEG/PNG/AVIF，文件名为 MD5(原始 URL) |
| `Images/` | 页面装饰图（水印/提示等小图） | 原样保留 |
| `Styles/` | CSS | 明文 |
| `WXTTSSeginfo/<synckey>/<chapterIdx>` | TTS 分段对齐 JSON（SSML 音素/区间标注） | 明文；**不含正文文本** |
| `tmp/` | 下载临时目录（下载期存在） | — |

另有特殊书籍形态：

- **CB / PDF 型**（目录名形如 `CB_*`）：正文页与整页图片都平铺在书根目录
  （`page_*.xhtml`、`image-N.jpeg`），且**图片文件同样是 WR721 加密**；
  书根还存在一个明文 PDF（`<bookId>.pdf`），可直接复制。
- 全局图片缓存：`Data/Library/Caches/com.hackemist.SDWebImageCache.default/`（明文）。
- 听书音频缓存：`Data/Documents/TTSAudioFile/*.wav`（明文）。

## 4. SQLite 数据库

主库：`Data/Documents/WeReadDB_<vid>.db`（明文，约 20+ MB）。关键表：

| 表 | 用途 |
|---|---|
| `WRBook` | 书目元数据：`bookId / title / author / format / isbn` 等（`encryptKey` 字段实测为空，密钥不在库中） |
| `WRChapter` | 章节表：`chapterIdx / chapterUid / title / wordCount`（标题明文，可作 Markdown 章节骨架） |
| `WRBookReader` | 阅读进度（`lastReadChapterIdx/Uid`） |
| `WRBookListener` | **听书进度**（`lastListenedChapterUid/Offset/Elapse/Time`） |
| `WROfflineBook` | 离线下载状态 |
| `WRAccountKV` | 账户级 KV（未发现加密密钥） |

其他缓存库：`WePublicDB.db`、`cc.db`、`ec.db` 等（与本项目提取路径无直接关系）。

> 读取方式：**复制 `db + -wal + -shm` 到临时目录后查询**（只读快照），绝不连接活库。

## 5. WR721 加密分析

以下为勘察阶段的关键发现（完整算法见 [wr721-algorithm.md](wr721-algorithm.md)）：

- **文件结构**：`"WR721KEY" + 24 字符 base64（encryptKey）+ AES-CBC 密文`；
  同书多个文件共用同一 encryptKey；密钥轮换时新旧钥并存（须逐文件派生）。
- **密钥存储**：
  - 主 LevelDB：`Documents/com.tencent.leveldb.vid_<vid>/*.ldb` 中的
    记录键 `EncryptKey721_<bookId>`，值为 base64 密钥（与文件头内嵌一致）；
  - 预加载 LevelDB：`com.tencent.leveldb.book_preload_<vid>/` 中的
    `EncryptKey_<bookId>`（下载临时路径 → 密钥的映射）。
- **二进制符号**（主程序字符串）：
  - `+[WREncryptedFileManager keyForBookId:]` / `decryptContentsOfFile:forBookId:isFileLost:`
  - `+[GYEncryptor inFileKeyWithData:]` / `AESDecryptData:key:` / `normalizeKey:`
  - `+[WRBook passwordWithEncryptKey:]`
  - `EncryptKey721_%@`、`WR721KEY`、`AESDecryptData error, path = %@`
- **最终结论**：三层信封 —— vid 派生材料 → 信封解密出密码 → 密码填充后作为文件 AES 密钥。

## 6. 已排除的算法假设（历史记录）

在定位到 `passwordWithEncryptKey:`（vid 信封）之前，以下假设均经实测排除：

| 类别 | 尝试 |
|---|---|
| AES 模式 | ECB / CBC / CTR / CFB / OFB（含 GCM 多布局） |
| 密钥形态 | base64 解码 16B；ASCII 字符串 16B / 24B（AES-192）；MD5 / SHA-256 派生 |
| IV 候选 | 全零、key 本身、vid 派生 IV、密文前 16B、MD5(key)、ASCII 切片 |
| 数据偏移 | header 后 0 / 16 / 32 字节起、跳过尾部 16B（tag 假设） |
| 其他算法 | XXTEA、简单重复 XOR、Android vid 派生方案直接套用 |
| 容器假设 | 明文为 XML / zip(PK) / zlib / gzip —— 均未出现合法魔数 |

这些排除项把问题收敛到「密钥存在二次变换」：最终证实为
**encryptKey 先经 vid 派生的 AES-128-CBC 信封解密出密码**，密码再作文件密钥。

## 7. 社区研究对比

| 项目 | 结论 |
|---|---|
| `blakehan/weread_decrypt`（GitHub，Go） | 安卓端缓存解密：揭示 vid → 密钥的派生算法（数字重映射 + AES-128-CBC），但其容器为安卓 `.res`（内嵌加密 zip），**与 iOS 的 WR721 不同构**，直接套用失败 |
| `whale4113/weread-downloader`、`drunkdream/weread-exporter` | 走网页 API / Canvas Hook，均**依赖联网**，不符合本地离线目标，排除 |
| WR721 专门逆向 | 未检索到公开资料；相关方法名（如 `AES128DecryptWithString:key:gIv:`）亦无公开出处 |

## 8. 动态分析可行性

| 手段 | 结论 |
|---|---|
| `lldb` attach | **被拒**：App Store release 签名不含 `get-task-allow`，iOS-on-Mac 应用同理 |
| 进程内存扫描 | 依赖 task port，同 lldb，不可行 |
| `sample <pid>` | 可用（输出线程名与地址栈），仅作辅助定位 |

最终采用**纯静态逆向**（selector → selref → 方法条目 → IMP → 定点反汇编）完成算法还原，
方法论详见 [wr721-algorithm.md](wr721-algorithm.md) §6。

## 9. 结论

1. 缓存数据（正文/图片/元数据）全部可在本机获取，无需联网；
2. WR721 算法完全还原并端到端验证（见算法文档）；
3. 提取程序应：自动发现容器、只读快照读库、逐文件派生密钥、图片 MD5/basename 本地映射、
   产物零 URL；
4. 风险点：Key 轮换、缓存不完整、图片被系统清理、App 升级改变格式 —— 均已在
   算法文档 §8 给出处理策略。

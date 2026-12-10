# 微信读书 WR721 缓存加密：算法定稿与提取方法论

> 状态：**算法已完全还原并通过端到端验证**（纯离线、零外发网络）
> 适用：微信读书 v10.x（iPad 应用运行于 Apple Silicon Mac；Android 端容器格式不同，见 §9）

## 目录

1. [结论摘要](#1-结论摘要)
2. [容器格式](#2-容器格式wr721)
3. [密钥体系（三层信封）](#3-密钥体系三层信封)
4. [解密参考实现](#4-解密参考实现)
5. [二进制证据（逆向依据）](#5-二进制证据逆向依据)
6. [逆向方法论（可复用）](#6-逆向方法论可复用)
7. [提取方法论（文本 + 图片，零网络）](#7-提取方法论文本--图片零网络)
8. [边界与特例](#8-边界与特例)
9. [可行性结论与合规边界](#9-可行性结论与合规边界)

---

## 1. 结论摘要

微信读书本地书籍缓存采用**书级信封加密**：

- **正文** `Text/*.xhtml` 与部分书籍的**整页图片** `image-N.jpeg` 均为 `WR721` 容器格式；
- 每个文件头部内嵌一个书级 `encryptKey`（24 字符 base64）；
- `encryptKey` 先用 **vid 派生的 AES-128-CBC 密钥**解出「密码」；
- 文件密文再用「密码循环填充 16 字节」派生的 AES-128-CBC（零 IV）解密，PKCS7 填充；
- 图片缓存（SDWebImage）为明文 JPEG/PNG/AVIF，文件名 = **MD5(原始 URL)**，可零网络映射取图。

算法链条（一览）：

```
encryptKey(24B base64, 书级)
   │ base64 解码 → 16B 信封密文
   ▼
AES-128-CBC( key = vid派生[0:16], iv = vid派生[16:32] )
   │ 去除 PKCS7 →「密码」（可打印 ASCII）
   ▼
fileKey = 密码循环填充至 16B
   │
AES-128-CBC( key=fileKey, iv=全零 ) 解密 file[32:]
   │ 去除 PKCS7
   ▼
明文（XHTML / JPEG / 其他原始文件）
```

验证数据点（多台样本实测）：

| 验证项 | 结果 |
|---|---|
| 正文解密（8 本 EPUB，共 242 页） | 全部输出合法 XHTML（标题/段落/引用块完整） |
| 章节交叉验证 | 解密文本与数据库章节标题、客户端显示一致 |
| 图片映射（EPUB 类） | 2862/2892 张命中本地缓存（其余为缓存被系统清理） |
| 图片解密（CB 型书籍） | 解密后为合法 JPEG（`FF D8 FF`） |
| PDF 型书籍 | 根目录 PDF 为明文（`%PDF`），可直接复制 |

## 2. 容器格式（WR721）

```
+-----------------+--------------------------------------+
| 32 字节 header  | ciphertext（AES-CBC 块对齐，PKCS7）  |
+-----------------+--------------------------------------+
header = "WR721KEY"（8 字节 ASCII）
       + encryptKey（24 字符 base64，解码为 16 字节）
```

要点：

- **同书多文件同钥**：一本书的页面与图片共享同一 `encryptKey`；
- **密钥轮换**：历史文件可能携带旧 key（实测：某书 `page_0` 为旧钥，其余为新钥）→ 提取时必须**逐文件按各自 header 派生**；
- **明文混入**：个别文件可能没有 WR721 头，按明文处理。

## 3. 密钥体系（三层信封）

### 3.1 第一层：vid 派生材料

```
vid（纯数字用户 ID）
   │ 十进制字符串循环重复，截取 32 字节
   ▼
mat32：前 16 字节 = key1，后 16 字节 = iv1
```

### 3.2 第二层：encryptKey 的来源

- 每个文件头部的 24 字符 base64 字段；
- 同值也保存在主 LevelDB：`com.tencent.leveldb.vid_<vid>` 中的
  记录 `EncryptKey721_<bookId>`；
- 预加载 LevelDB `com.tencent.leveldb.book_preload_<vid>` 中另存有
  `EncryptKey_<bookId>`（下载临时路径 → 密钥的映射）。

### 3.3 信封解密：encryptKey → 密码

```
blob = base64_decode(encryptKey)        # 16B
password = AES-128-CBC-decrypt(blob, key1, iv1)   # 去 PKCS7
```

实测结果为 9 字符可打印 ASCII 密码（如字母/数字/符号组合），并带标准 PKCS7 填充。

### 3.4 normalizeKey 规则（决定文件层 AES 密钥长度）

| 输入长度 | 处理 | 实际算法 |
|---|---|---|
| ≥ 32 | 取前 32 字节 | AES-256 |
| 24 ~ 31 | 取前 24 字节 | AES-192 |
| 16 ~ 23 | 取前 16 字节 | AES-128 |
| < 16 | 循环重复填充到 16 字节 | AES-128 |

> 只有**文件层**使用 normalizeKey；信封层固定 AES-128-CBC。

### 3.5 文件层解密

```
fileKey = normalizeKey(password)
plain = AES-128-CBC-decrypt(file[32:], key=fileKey, iv=全零)   # 去 PKCS7
```

加密过程为严格逆过程（由二进制 `encryptFileForBookId:originalEncryptKey:atPath:toPath:`
证实：header = `"WR721KEY" + encryptKey`，随后追加 `AESEncryptData(明文, 密码)`）。

## 4. 解密参考实现

```python
def derive_password(encrypt_key_b64: str, vid: str) -> bytes:
    vid_b = vid.encode()
    mat = (vid_b * (32 // len(vid_b) + 1))[:32]
    blob = base64.b64decode(encrypt_key_b64)          # 16B 信封密文
    return strip_pkcs7(aes128_cbc_decrypt(blob, mat[:16], mat[16:32]))

def file_key(password: bytes) -> bytes:
    return (password * (16 // len(password) + 1))[:16]

def decrypt_wr721(data: bytes, vid: str) -> bytes:
    assert data[:8] == b"WR721KEY"
    ekey = data[8:32].decode("ascii")
    fk = file_key(derive_password(ekey, vid))
    return strip_pkcs7(aes128_cbc_decrypt(data[32:], fk, b"\0" * 16))
```

工程实现见本仓库 `app/weread_app/crypto.py`（纯 Python AES，无 OpenSSL 依赖）
与 `tools/extract_books.py`（无界面批量提取 CLI）。

## 5. 二进制证据（逆向依据）

均为主程序内实测符号与地址（v10.0.0，不同版本可能偏移变化，方法见 §6）：

| 符号 / 方法 | 作用 |
|---|---|
| `-[WREncryptedFileManager decryptContentsOfFile:forBookId:isFileLost:]` | 文件解密总入口：取 inFileKey → `subdataWithRange(32, len-32)` 取密文 → AES 解密 |
| `+[GYEncryptor inFileKeyWithData:]` | 读 header 前 32B → UTF8 → 校验 `WR721KEY` 前缀 → 取 24 字符 → 交给 `WRBook passwordWithEncryptKey:` |
| `+[WRBook passwordWithEncryptKey:]` | 信封解密：b64 解码 encryptKey；`stringWithFormat:@"%llu"` 取 vid 并循环填充 32B；前 16B 作 key、后 16B 作 IV；调用 `AESDecryptData:key:iv:` |
| `+[GYEncryptor AESDecryptData:key:]` | 转发 thunk（iv=nil）→ `AESDecryptData:key:iv:` |
| `+[GYEncryptor AESDecryptData:key:iv:]` | `normalizeKey:` 后调用 `CCCrypt(kCCDecrypt, kCCAlgorithmAES, kCCOptionPKCS7Padding, …)` |
| `+[GYEncryptor normalizeKey:]` | 按长度裁剪/循环填充到 16/24/32 字节 |
| `+[GYEncryptor encryptFileForBookId:originalEncryptKey:atPath:toPath:]` | 逆过程：证明 header 构造与 body 加密方式 |
| `+[WREncryptedFileManager keyForBookId:]` | 书级密钥读取（LevelDB） |

调用链：

```
解密文件
  └─ inFileKeyWithData:
       └─ passwordWithEncryptKey:        (vid 派生 key/iv → 信封解密)
  └─ AESDecryptData:key:  (iv = nil → 零 IV)
       └─ normalizeKey:
       └─ CCCrypt(decrypt, AES, PKCS7)
```

## 6. 逆向方法论（可复用）

在不具备动态调试条件（release 签名禁止 attach）时，采用纯静态逆向：

1. **selector 定位**：在 `__objc_selrefs` 中找到选择器引用；
2. **方法条目反查**：全段扫描「相对方法条目」（`条目地址 + int32 偏移 == selref/字符串地址`），
   命中后即定位于 `__TEXT,__objc_methlist`，`IMP = 条目地址 + 8 + int32 偏移`；
3. **桩解析**：方法体内 `bl` 目标若落在 selector stub 区，解码该 stub 的 `adrp + ldr`（selref）
   读出选择器名；外部 C 函数桩通过 `__got` 绑定表确认（如 `_CCCrypt`）；
4. **定点反汇编**：`llvm-objdump --disassemble --start-address/--stop-address` 查看目标区间；
5. **chained fixups**：读取类/类别指针时按 `target:36 + high8:8` 编码解码（不能以 bit63 作门槛）。

## 7. 提取方法论（文本 + 图片，零网络）

### 7.1 文本

1. 枚举 `Library/<vid>/Books/<bookId>/Text/*.xhtml`（CB/PDF 型书籍为书根 `page_*.xhtml`）；
2. 逐文件按自身 header 派生 fileKey 解密 → XHTML；
3. 解析块级元素转 Markdown：
   - `h1-h6` → `#` 级标题（同名标题去重）；
   - `p / li / blockquote / figcaption` → 段落；
   - `img` → 图片引用；
4. 文件名自然排序（`cover` → `copyright` → `page_N_split_M` / `SectionXX_YYYY` 数字序）；
5. 书名/作者/章节表来自 SQLite `WRBook` / `WRChapter` 的只读快照（不连活库）。

### 7.2 图片（三类来源，全部本地）

| 书籍类型 | 图片来源 | 映射方式 |
|---|---|---|
| 普通 EPUB | 书目录 `com.hackemist.SDWebImageCache.cachedImages/` + 全局缓存 | **MD5(URL) = 缓存文件名**（SDWebImage 规则），直接复制 |
| CB / PDF 型 | 书根目录 `image-N.jpeg` | 解密后 XHTML 中 img URL 的 **basename** 与本地文件同名；图片本身也是 WR721，先解密再落盘 |
| 全文 PDF | 书根目录 `<bookId>.pdf` | 明文 PDF，直接复制 |

### 7.3 输出结构与净化规则

```
<输出目录>/<书名>/
├── <书名>.md       # 标题 + 作者 + 正文 + 本地图片引用
├── images/          # 仅被正文引用的图片（去重）
└── meta.json        # 页数/失败页数/密钥数/图片计数（不含任何 URL）
```

零网络 / 零链接规则：

- 解密文本中的 `https://…` 图片地址**仅用于计算 MD5 / basename 做本地索引**，程序不发起任何网络请求；
- Markdown 中的图片一律改写为本地相对路径 `images/xxx`；缓存未命中写占位注释，**不保留原 URL**；
- 正文中的 `http(s)://`、`www.`、`data:` 字样替换为「［链接已移除］」；`<a href>` 链接丢弃、仅保留文字；
- 写盘前做全文正则审计兜底。

## 8. 边界与特例

| 场景 | 处理 |
|---|---|
| 密钥轮换（同书新旧钥并存） | 逐文件按 header 派生，按 encryptKey 缓存密码 |
| 明文文件混入 | 无 WR721 头按明文解析 |
| 缓存不完整（仅部分章节） | 提取已缓存部分，meta 记录页数与失败页 |
| 图片被系统清理 | 占位注释 + meta 记录，不联网补取 |
| App 更新改变算法/布局 | 以 §6 方法论重新定位符号；先单页验证再批量 |
| CB / PDF 型书籍 | 页面、图片均为独立 WR721 文件；明文 PDF 可直接复制 |

## 9. 可行性结论与合规边界

- **可行性**：算法完全闭合、纯离线可复现；本仓库 `app/` 提供开箱即用的桌面工具，
  `tools/extract_books.py` 提供无界面批量提取。
- **社区对比**：Android 端缓存（`.res` 容器：vid 数字重映射派生 key/iv + 内嵌加密 zip）
  已有公开实现；iOS/macOS 的 `WR721` 容器与其不同构，本项目为独立逆向结果。
- **合规**：仅用于处理**本机自有缓存**的个人阅读备份；不破解网络服务、不访问解密内容中的任何 URL、
  不传播解密内容、不用于商业用途。请遵守微信读书用户协议与著作权法律法规。

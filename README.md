# th06nc-extractor

东方红魔乡 New Classic（TH06NC）资源提取、转换与校验的一体化工具。

从 0.2.0 开始，原先散落在根目录的多个脚本已经合并为一个 Python 包；当前 0.8.0 提供：

- **统一的输出目录**：解包资源一次写到最终位置，不再维护 `extracted` / `extracted-organized` 两套副本。
- **桌面图形界面**：Tkinter 编写，窗口可随屏幕调整并支持纵向滚动，可选择游戏目录和输出目录、按资源包 / 通配符按需提取。
- **命令行**：`th06nc-extractor`（以及直接启动界面的 `th06nc-extractor-gui`）。命令和生成的可执行文件刻意不叫 `th06nc`，避免与游戏本体 `th06nc.exe` 重名。
- **红魔乡版本识别**：自动区分新典（`th06nc.exe` + `data/` 下的 PKGL 资源包）和原典（`th06c.exe` + 根目录 `th06*.dat` PKGL 资源包），两者共用同一套 PKGL / DDS / ECL 管线；如果误选了 2002 原版或汉化版的标准 TH06 DAT 目录，会明确提示改用 [thunpack](https://github.com/VincentDirac/thunpack) / `thtk`，不会误认成原典。
- **TOML 配置**：记住常用选项，也支持每个配置项单独覆盖。
- **内置 ECL 解析器**：针对 TH06NC 的反汇编（`.asm`）与结构化 JSON，已识别 NC 新增的 opcode 200 / 201 与 timeline 14，不再报未知警告；同时随包附带可用的 `thecl.exe` 生成参考输出。
- **版本对比**：`diff` 命令在内存中比较两个游戏版本的资源包与外部文件，不解包、不占磁盘，并可只把新增 / 变化的文件提取出来。
- **逐文件、逐行查看**：图形界面的版本对比与“目录对比”都能并排查看文本差异；除了整行红绿底色外，还会像 Notepad-- 一样在行内进一步高亮真正改动的字符。目录对比以可展开的文件夹树展示两侧差异（支持全部展开 / 收起），点击 CSV / JSON / 代码 / ECL / MessagePack 查看逐行 diff；图片可预览并用系统默认应用打开。
- **BGM 解密**：把 `data/bgm`、`data/bgm2` 下无法直接播放的私有 `.opus` 转成标准 Ogg Opus（`.ogg`）；可选读取 `th06MD.dat` 里的 `.pos` 循环点并写入 `LOOPSTART` / `LOOPEND` 标签。
- **贴图原生转换**：BC1–BC7 与未压缩 BGRA/RGBA 等 DDS 全部由原生解码完成，两个已知游戏版本都不需要 FFmpeg；DDS→PNG 默认使用保守的多线程（`texture_workers`，自动最多 3 线程、1 GiB 估算内存预算，可设为 1 关闭）。
- **EXE 指纹与已知构建**：`check` 记录 `exe_sha256` / `exe_size`，命中已知 Steam 构建时显示 build 号、版本与官方公告日期（`25160848` 首发、`25306795` 1.0.6、`27253772` 1.0.8、`27438036` 1.0.8 之后的小更新）；同时区分游戏内一直沿用的作品版本 ver 1.03 与 `1.0.x` 发行版本号。
- **独立可执行文件**：PyInstaller 打包的 `th06nc-extractor.exe` 与 `th06nc-extractor-gui.exe`，目标机器无需 Python。

## 快速开始

```powershell
uv sync --all-groups
uv run th06nc-extractor gui
```

或者直接跑完整流程：

```powershell
uv run th06nc-extractor run --game "D:\Games\TH06NC" --output "D:\Games\TH06NC-extracted"
```

`--game` / `--output` 都可以省略；没有指定时使用配置文件中的值。游戏路径可以是新典目录（`th06nc.exe` + `data/`）、原典目录（`th06c.exe` + 根目录 PKGL `th06*.dat`）、对应的 EXE、`data` 文件夹或某个 `.dat` 文件，工具会自动归一化到游戏目录并识别版本。

不使用 uv 时也可以 `pip install -e .` 后运行 `th06nc-extractor`。

## 图形界面

`uv run th06nc-extractor gui`（或不带任何子命令）会打开桌面窗口：

1. 选择游戏目录，界面会立即显示识别到的版本（新典 / 原典）、EXE、数据目录和资源包数量。
2. 需要时修改输出目录；留空则输出到游戏目录旁的 `<游戏目录名>-extracted`。
3. 在“处理选项”中勾选需要的步骤：解包、EXE 资源清单、MessagePack 解码、本地化对照表、ECL 解析、调用 `thecl.exe`、BGM 解密、写入 BGM 循环点（`.pos` → Ogg 标签）、DDS 转 PNG、跳过已有 PNG、运行前清理输出。右侧“贴图线程”选择 DDS→PNG 的并行度，默认“自动（最多 3 线程）”，选 `1` 可关闭多线程。
4. 点击“按需选择…”可以打开资源选择对话框：
   - 列出每个资源包以及“筛选匹配 / 包内资源”数量，点击行切换勾选；
   - 输入通配符筛选，支持 `*.ecl`、`ecldata1.ecl`、`!*.dds` 等，也提供 ECL / 贴图 / 动画 / 本地化 / 音频 / 脚本快捷按钮；
   - 实时预览匹配结果，确定后写回本次配置。
5. 在“1 路径”卡片中可以打开两个对比窗口：
   - **版本对比（不解包）…**：选择旧 / 新版本目录，填写筛选或资源包，选择“仅元数据”“提取新增 / 变化文件”“提取 DDS 时转 PNG”。结果按文件列出差异；点击左侧资源即可在右侧查看并排逐行差异、图片预览或二进制信息，本地化 `.msgpack` 会自动解码成规范 JSON 再比较，可保存 JSON 报告。
   - **目录对比…**：选择任意两个目录（例如两版分别运行 `run --include localization.msgpack` 后生成的 `decoded/th06IN`），结果按**文件夹树**列出新增 / 移除 / 变化文件（目录在前、同级按名称排序，双击或点击箭头展开 / 收起，另有“全部展开 / 全部收起”）；文件夹会汇总后代状态并用颜色标出，例如仅新增为绿色、仅移除为红色、混合变化为橙色。点击 CSV、JSON、代码等文本文件查看带行号和红绿底色的并排逐行差异，**行内真正改动的字符还会用更深的红 / 绿底色单独高亮**；可用“上一处 / 下一处”跳转。图片（含 DDS）显示缩略图，并可用默认应用打开左侧 / 右侧文件；Binary 文件显示大小、SHA-256 与首个不同字节。
   - 两个对比窗口都可以直接**最大化 / 拖动缩放**；右上角“**收起设置**”会隐藏路径与筛选表单，把高度全部留给差异区。双击文件树中的文件，或点击详情工具栏的“**独立窗口**”，会像 Notepad-- 一样弹出单独的可最大化“文件对比”窗口，逐行差异与行内高亮占满整个窗口。
6. 处理在后台线程运行，可以随时停止；完成后日志和输出目录按钮可用。

窗口初始大小会根据屏幕分辨率自动调整，内容区域带纵向滚动条，高 DPI 或较小屏幕下不会再出现底部按钮被截断的情况。滚动条、树视图表头、下拉框和详情工具按钮都使用统一的扁平浅色样式；两个对比窗口在尚未对比或正在对比时显示居中的空状态卡片，结果区只在有内容后出现。对比窗口最大化或缩放后，并排文本窗格会按比例重新填满宽度，不再在右侧留下空白；大文件比较使用前缀 / 后缀裁剪、按需读取单个资源与索引缓存，切换选中项时会做短暂防抖。

配置在开始处理或关闭窗口时自动保存到用户配置目录。

## 命令行

```powershell
uv run th06nc-extractor check --game "D:\Games\TH06NC"
uv run th06nc-extractor run --game "D:\Games\TH06NC"
uv run th06nc-extractor config show
uv run th06nc-extractor config set game_dir "D:\Games\TH06NC" parse_ecl true
```

`check` 会识别版本、资源包与外部工具，并记录游戏 EXE 的 SHA-256 与大小（文本和 `--json` 都包含 `exe_sha256`、`exe_size`、`known_build`）。命中已知 Steam 构建时还会显示对应 build 号、版本与官方公告日期（日本日期）：`25160848` = 首发版本（2026-09-09）、`25306795` = 1.0.6（2026-09-24）、`27253772` = 1.0.8（2026-12-10）、`27438036` = 1.0.8 之后的小更新（2026-12-17）；其他构建只记录哈希。

注意版本号体系的区别：原典与新典的游戏内标题画面和 `readme.txt` 至今都写 **ver 1.03**（1.0.6 与 1.0.8 的 `readme.txt` / `omake.txt` 完全相同，续接原版红魔乡 1.02f 谱系，`26/09/10 ver 1.03` 条目记录 Classic/NewClassic 化），这是作品版本号；`1.0.6`、`1.0.8` 是官方更新公告里的发行版本号，二者不是一套编号。

常用 `run` 选项：

| 选项 | 说明 |
| --- | --- |
| `--game DIR` | 游戏目录、EXE、data 目录或 DAT 文件 |
| `--output DIR` | 输出目录；留空为 `<游戏目录>-extracted` |
| `--handoff-dir DIR` | 可选：额外导出供 thunpack 直接读取的平铺原始目录（自动附带 `th06c.exe` / `th06nc.exe` 与 `handoff.json`） |
| `--packages A,B` | 只处理指定资源包（不带 `.dat` 也可以） |
| `--include "*.ecl,!bad*"` | 按需筛选资源，逗号分隔，`!` 表示排除；同样作用于 BGM `.opus` 文件 |
| `--layout category\|package` | 资源目录布局，默认按类型分组 |
| `--extract-packages / --no-extract-packages` | 启用 / 禁用 DAT 解包 |
| `--exe-resources / --no-exe-resources` | 启用 / 禁用 EXE 资源清单 |
| `--decode-msgpack / --no-decode-msgpack` | 启用 / 禁用 MessagePack 解码 |
| `--localization-tables / --no-localization-tables` | 启用 / 禁用本地化拆分与对照表 |
| `--parse-ecl / --no-parse-ecl` | 启用 / 禁用内置 ECL 解析 |
| `--use-thecl / --no-use-thecl` | 启用 / 禁用外部 `thecl.exe` 参考输出 |
| `--thecl FILE` | 指定 `thecl.exe` 路径；留空使用随包版本 / `THECL_PATH` / `PATH` |
| `--thecl-map FILE` | 指定 thecl 使用的 eclmap；留空自动生成内置 TH06 名称表 |
| `--bgm / --no-bgm` | 启用 / 禁用 BGM `.opus` 解密为可播放 `.ogg` |
| `--embed-bgm-loop-points / --no-embed-bgm-loop-points` | 可选：把 `.pos` 循环点写入 Ogg Opus 的 `LOOPSTART` / `LOOPEND` 注释（默认关闭） |
| `--textures / --no-textures` | 启用 / 禁用 DDS 转 PNG |
| `--skip-existing-textures / --no-skip-existing-textures` | 启用 / 禁用跳过已有 PNG |
| `--texture-workers N` | DDS→PNG 线程数：`0` 自动（默认，最多 3），`1` 关闭多线程串行 |
| `--ffmpeg FILE` | 指定 FFmpeg 路径（仅极少数非原生支持的 DDS 格式兜底） |
| `--clean-output` | 运行前清空由本工具创建的输出目录 |
| `--dry-run` | 只检查路径与步骤，不写文件 |
| `--json` | 以 JSON 输出结果 |

`run` 在完整性校验发现问题时退出码为 `1`，正常为 `0`。

### 按需提取示例

```powershell
# 只提取 ECL 脚本并解析
uv run th06nc-extractor run --game "D:\Games\TH06NC" --include "*.ecl"

# 提取除贴图外的全部资源
uv run th06nc-extractor run --game "D:\Games\TH06NC" --include "!*.dds"

# 只处理两个资源包中的 ECL 和 MessagePack
uv run th06nc-extractor run --game "D:\Games\TH06NC" `
  --packages th06CM,th06ST --include "*.ecl,*.msgpack"

# 只解密 BGM（不拆 DAT）
uv run th06nc-extractor run --game "D:\Games\TH06NC" --include "*.opus" `
  --no-extract-packages --no-exe-resources --no-decode-msgpack `
  --no-localization-tables --no-parse-ecl --no-textures

# 预演，不写任何文件
uv run th06nc-extractor run --game "D:\Games\TH06NC" --include "*.ecl" --dry-run
```

筛选规则按顺序求值：不带 `!` 的规则表示包含，带 `!` 的规则表示排除；显式排除优先于之前的包含，后面的包含又能重新选中。没有任何正向规则时默认全选（所以 `!*.dds` 就是“除贴图外全部”）。规则不区分大小写，支持 `data/` 前缀；不含 `/` 的规则匹配文件名，含 `/` 的规则匹配包内相对路径。未选中的资源仍会以 `selected: false` 保留在 `manifests/<包名>.json` 中，方便 EXE 清单审计；完整性校验只要求选中的资源存在。

`--include` 也会过滤 `bgm` / `bgm2` 下的 `.opus` 文件，所以只写 `--include "*.ecl"` 时不会顺带解密 BGM；不写 `--include` 时默认处理全部 BGM。

## 版本对比（不落盘）

不想为了比较 1.0.6 和 1.0.8 把两版都完整解包时，用 `diff` 子命令（图形界面中的“版本对比（不解包）…”提供同样的能力与逐行查看）。它在内存里读取 PKGL 索引、按需解密 / 解压资源并计算哈希，只有显式指定 `--extract-changed` 才写文件：

```powershell
# 默认：逐资源比较内容（SHA-256），只读、不解包到磁盘
uv run th06nc-extractor diff --old "D:\Code\th06nc" --new "D:\Program Files (x86)\Steam\steamapps\common\th06nc"

# 最快：只比较名称和解压后大小，不做任何解压，5 秒左右
uv run th06nc-extractor diff --old ... --new ... --metadata-only

# 只把某几张变化的贴图拆出来看：自动转成 PNG（原生解码）
uv run th06nc-extractor diff --old ... --new ... --include "frame_tutorial*.dds" --png --extract-changed changed-108

# 只看翻译内容差异（localization.msgpack 会额外做逐 key / 逐语言对比）
uv run th06nc-extractor diff --old ... --new ... --include "localization.msgpack" --extract-changed loc-108

# 保存完整 JSON 报告，并且只把新版本中新增 / 变化的文件提取出来
uv run th06nc-extractor diff --old ... --new ... --report diff.json --json --extract-changed changed-108

# 只看某个包或某类资源
uv run th06nc-extractor diff --old ... --new ... --packages th06ST,th06TL --include "*.ecl,*.dds"
```

`diff` 会比较：

- 两边所有 `data/*.dat`（按包名 + 资源名对应）：新增、移除、变化、相同；内容模式对同名资源解码后比较 SHA-256（大小不同直接判为变化，大小相同但内容不同也能识别），元数据模式只比大小并标记为 `same_size`；
- 如果资源是 MessagePack 本地化表（如 `localization.msgpack`），内容模式还会解析成 `{key: {语言: 文本}}` 并输出结构化差异：新增 / 移除 / 修改了哪些 key、每条修改涉及哪些语言、修改前后的文本（完整 old/new 在报告里）；`--extract-changed` 时另写 `DIR/translation-diff.json`；
- `data/` 下的外部文件（`bgm/`、`bgm2/` 等，排除 `.dat`）：新增、移除、变化、相同；
- 游戏可执行文件的大小与哈希。

`--extract-changed DIR` 只写出**新版本**中 `added` / `changed` 的资源：资源包内容写到 `DIR/<包名>/<包内路径>`，外部文件写到 `DIR/loose/<相对 data 的路径>`，未变化和只存在于旧版本的文件不会写出。`--png` 会让提取出的 DDS 旁边再生成一张同名 PNG，方便直接打开查看（仍是原生解码，不需要 FFmpeg）；如果只对贴图感兴趣，配合 `--include "*.dds"` 或 `--include "frame_tutorial*.dds"`、`--include "*.dds,!*_4k.dds"` 可以只拆出变化的那部分。`--include` 支持与 `run` 相同的 glob / `!` 排除规则。

实测 1.0.6 → 1.0.8（本机两个版本，内容模式约 36 秒，全程不落盘）：

- 资源包：新增 1（`th06sim_v10F.dat`），变化 5，未变 2（`th06ED`、`th06MD`）；
- 资源：新增 68，变化 246，相同 1537，移除 0，错误 0；
- 翻译（`th06IN/localization.msgpack`）：新增条目 157，移除 0，修改 17 条（23 个语言单元格），例如 `MD_00_DESC` 的 zh-CN / zh-TW 把“NewClassic”改成了“新典”；`--include "localization.msgpack"` 约 6 秒完成；
- 变化 / 新增的贴图示例：`frame_tutorial*.dds`（CM）、`replay00_ko.dds`（TL）、`intext_4k_zh-CN.dds`（IN）等；
- 外部文件：36 个 BGM 全部相同；可执行文件大小 5,857,792 → 7,303,472 字节，内容变化；
- `--metadata-only` 约 5 秒，给出 68 新增 / 57 大小变化 / 1726 大小相同（其中 246 个同大小资源只有在内容模式下才能识别为变化）。

### 图形界面逐行查看与目录对比

如果只想看本地化更新的具体行，而不是二进制 `localization.msgpack`，有两种方式：

1. **直接看游戏版本对比**：在“版本对比（不解包）…”里筛选 `localization.msgpack` 开始对比，选中结果里的 `th06IN/localization.msgpack`，右侧会把新旧两边都解码成按 key 排序的规范 JSON 后做并排逐行对比（新增、修改、删除行分别高亮，可用“上一处 / 下一处”跳转，也可以“用默认应用打开”导出成 `.json` 查看）。
2. **对比导出的 CSV / JSON**：先对两个版本分别运行（只处理本地化，几秒钟）：

   ```powershell
   uv run th06nc-extractor run --game "D:\Code\th06nc" --output out-106 --include "localization.msgpack"
   uv run th06nc-extractor run --game "D:\Program Files (x86)\Steam\steamapps\common\th06nc" --output out-108 --include "localization.msgpack"
   ```

   每个输出目录的 `decoded/th06IN/` 下会有 `localization_ja_zh-CN.csv`、`localization_zh-CN.json` 等文件。打开图形界面的“目录对比…”，左右分别选择 `out-106/decoded/th06IN` 与 `out-108/decoded/th06IN`（筛选可填 `localization_*`），点击某个 CSV / JSON 即可逐行查看差异；也可以比较任意其他目录。

目录对比的行为：

- 默认按内容哈希比较；也可以勾选“仅比较名称和大小”快速筛选。自动忽略 `.git`、`__pycache__` 等目录；支持 `*.csv,*.json`、`!*.dds` 等筛选。
- 文本文件按原始格式逐行并排对比，保留行号，旧行红色、新行绿色，空位灰色；打开文件时自动跳到第一处差异。
- 图片（PNG / JPG / BMP / GIF / WebP，以及 DDS 原生解码）左右显示缩略图；工具栏的“用默认应用打开左侧 / 右侧”会调用系统默认程序（DDS 会先解码到临时 PNG 再打开），“打开所在位置”在资源管理器中显示；这样也弥补了只能内嵌预览、不能调用其他应用的不足。
- 其他二进制文件显示大小、SHA-256 和首个不同字节偏移，同样可用外部应用打开。

## 与 thunpack 的分工

[thunpack](https://github.com/VincentDirac/thunpack) 是通用的东方正作素材一键解包器（Rust，内置 thtk），两个项目按容器类型分工：

- **2002 原版 / 汉化版的标准 TH06 DAT**（`th06_*.DAT`、`th06c_*.DAT` 或单包）以及其他正作（TH07–TH20）：交给 `thunpack` 用内置 `thdat` 解包；本工具识别到这类目录时也会提示改用 `thunpack` / `thtk`。
- **红魔乡原典 / 新典的 PKGL 归档**：由本工具原生解析（`pkgl.py`），不依赖 `thdat-nc`，并继续支持 DDS 原生解码、私有 `.opus` BGM、NC ECL 扩展指令、版本/目录对比。
- `thunpack` 0.4.1 起可选接入第三方 `thdat-nc` 来拆 PKGL，方便把 PKGL 也纳入它的一键流程；该后端不是 `thunpack` 自带组件，DDS / 私有 OPUS / NC ECL / 对比等完整处理仍以本工具为准。
- `run --handoff-dir DIR` 可以额外导出 **thunpack 兼容的平铺交接目录**：所有原始归档成员（不按分类 / 资源包分层）平铺在目录根下，原典 / 新典会自动附带各自的 `th06c.exe` / `th06nc.exe` 作为识别标记，并写入 `handoff.json`。`thunpack 0.4.1+` 可直接把它当作散装 TH06 目录读取（新典同样包含 `anm`、`msg*.dat`、`end`、`ecl` 等，0.4.0 只识别 `th06c.exe`）：

  ```powershell
  uv run th06nc-extractor run --game "D:\Code\th06c" --output out-th06c --handoff-dir out-th06c\handoff
  thunpack.exe unpack out-th06c\handoff --out out-th06c-thunpack --no-clean
  ```

  - 不使用 `--include` 时导出全部原始资源；使用筛选时 `handoff.json` 会标记 `filtered: true` 且只包含选中项。
  - 同名且内容相同的重复资源（如 `ver0103.dat`）只保留一份；同名但内容不同会放进 `_conflicts/<包名>/` 并在报告中提示。
  - 不会把 PKGL 的 `th06*.dat` 放进 handoff 目录；新典 handoff 需要 `thunpack 0.4.1+`，MSG / ECL / 对话可正常处理；新典 / 原典的 ANM 与红魔乡系一样只有外部贴图引用（`hasData: 0`），`thunpack` 只生成 `anm/anm.txt` 元数据清单并给出警告（修复后的版本不再误报成功），ANM 贴图由本工具从 DDS 解码。`thunpack 0.4.2+` 会直接把 `.end` 结局文本转存为文本，无需 `thmsg`。
  - handoff 目录必须是空目录、尚不存在，或是本工具之前生成的目录（带 `handoff.json` 标记）；不会写入游戏目录或输出目录的保留子目录。

## 输出目录

```text
<output>/
├── .th06nc-output                  # 工具创建的标记，安全清理时使用
├── resources/                      # 解包后的资源（category 布局示例）
│   ├── scripts/<包名>/...
│   ├── localization/<包名>/...
│   ├── textures/<包名>/...
│   ├── audio/<包名>/...
│   ├── text/<包名>/...
│   ├── animation/<包名>/...
│   ├── metadata/<包名>/...
│   └── other/<包名>/...
├── manifests/<包名>.json           # DAT 清单与筛选 / 输出状态
├── decoded/
│   ├── <包名>/...                  # MessagePack 转 JSON、本地化分语言文件与对照表
│   └── ecl/<包名>/<脚本>.ecl.asm   # 内置 ECL 反汇编
│       ├── <脚本>.ecl.json         # ECL 结构化 JSON
│       └── <脚本>.ecl.thecl.asm    # 外部 / 随包 thecl.exe 参考反汇编（启用时）
├── textures-png/<包名>/...         # DDS 转换结果
├── audio-ogg/
│   ├── bgm/<曲名>.ogg              # data/bgm 解密后的 Ogg Opus
│   └── bgm2/<曲名>.ogg             # data/bgm2 解密后的 Ogg Opus
└── reports/
    ├── run.json                    # 本次运行总报告
    ├── audit.json                  # 完整性校验
    ├── audio.json / ecl.json / msgpack.json / localization.json / textures.json
    ├── exe-resources.json          # EXE 内嵌资源路径清单
    └── th06.eclm                   # 自动生成的 thecl eclmap
```

默认分类为：`.ecl/.end/.std` → `scripts`，`.json/.msgpack` → `localization`，`.dds/.png` → `textures`，`.wav/.opus` → `audio`，`.txt` → `text`，`.anm` → `animation`，`.pos/.dat` → `metadata`，其余 → `other`。可以用配置项 `category_overrides` 按扩展名追加或覆盖分类，例如 `category_overrides = { ".bin" = "misc" }`。

`--layout package` 会改成 `resources/<包名>/...` 的原始路径布局，后续解码、贴图、ECL 阶段会自动适配。

## BGM 音频解密

`data/bgm` 与 `data/bgm2` 中的 `.opus` 并不是普通 Ogg 文件，而是 TH06NC 自有的固定记录封装：40 字节文件头 + 每条 488 字节的记录（4 字节长度、4 字节引擎字段、最多 480 字节的裸 Opus 数据包）。工具会：

1. 扫描 `bgm_dirs`（默认 `bgm`、`bgm2`）下的 `*.opus`；
2. 按固定记录拆分出 Opus 数据包，按 TOC 计算每包采样数（20 ms = 960 采样）；
3. 生成 `OpusHead` / `OpusTags` 和标准 Ogg 页面（CRC32 按 Ogg 规范计算，一个音频包一页，末页带 EOS），写入 `audio-ogg/<目录>/<同名>.ogg`；
4. 如果文件本身就是标准 `OggS` 文件，则原样复制为 `.ogg`；
5. 在 `reports/audio.json` 记录每个文件的包数、时长、状态，以及可选的循环点信息。

解密后的 `.ogg` 可直接用 foobar2000、ffmpeg、VLC 等播放。用 ffmpeg 校验 1.0.6 与 1.0.8 两个版本各有 36 个 BGM 文件（bgm 18 + bgm2 18），全部可以正常解码。

### 可选：写入循环点

新典的循环点保存在 `th06MD.dat` 里的 `.pos` 文件中（8 字节，两个 little-endian `uint32`，按 44.1 kHz 采样帧记循环起止；`bgm/` 曲目用 `th06_xx.pos`，`bgm2/` 用 `th06_xxo.pos`）。默认不写入 Ogg；开启 `--embed-bgm-loop-points`（或配置 `embed_bgm_loop_points = true`，或 GUI 勾选“写入 BGM 循环点”）后：

- 需要本次同时解包了 `th06MD.dat` 并保留了 `*.pos` 资源，否则会在警告中给出未找到循环点的数量；
- 循环点按 `48000 / 44100` 换算成 48 kHz 采样点，写入 Ogg Opus 注释 `LOOPSTART=<n>` / `LOOPEND=<n>`，超出曲目总长的值会截断到末尾；
- `reports/audio.json` 的每个结果会多出 `loop_start` / `loop_end` 字段，摘要包含 `loop_points_embedded` / `loop_points_missing`；
- 对已经是标准 `OggS` 的文件仍原样复制，不改写标签。

原版 / 原典的 BGM 是散装 WAV，本步骤不转码 WAV，也不会修改它们的 `.pos`；需要循环信息时可直接读取 `resources/...` 中保留的 `.pos`。

## ECL 解析与 thecl

内置解析器用纯 Python 实现 TH06NC 的 ECL v1 格式：

- 文件头：子程序数量、3 条时间线偏移、子程序偏移表；
- 子程序指令（`i32 time, u16 opcode, i16 size, u8 flags, u8 rank, u16 param_mask`）与 `0xFFFF` 终止符；
- 时间线指令（`i16 time, i16 arg0, u16 opcode, i16 size`）与 `(-1, 4)` 终止符；
- 指令名、参数签名与全局寄存器名参考 thtk 的 `thecl`（`thecl06.c`）以及 `ExpHP/truth` 的 `map/th06.eclm`；
- 自动识别 `$I0`、`%F0`、`DIFFICULTY`、`RANK` 等全局寄存器，解析跳转标签（如 `Sub0_40`），按 CP932 解码并转义字符串，输出难度标记（如 `!E`）；
- 保留单精度浮点精度（`.8g`，例如 `1.5707964f`）。

### TH06NC 的扩展指令

TH06NC 的脚本在红魔乡原版 ECL 基础上增加了新指令。参考 [Renko6626/th06nc-re-data](https://github.com/Renko6626/th06nc-re-data) 的逆向结果（`mapfiles/th06nc.eclm` 与 README），实测 1.0.6 / 1.0.8 中：

| 编号 | 名称 | 签名 | 说明 |
| --- | --- | --- | --- |
| opcode 200 | `shoot_offset_polar`（暂定名） | `fff` | 极坐标版 `shoot_offset`：`(cos(arg0)*arg1, sin(arg0)*arg1, 0)`，第 3 个参数未使用；`ecldata7.ecl` 中 4 条 |
| opcode 201 | `bullet_pattern_mode_134` | `ssSSffffS` | 与原版 67..75 共用处理函数，把 `aim_mode` 设为 134；`ecldata6.ecl` 中 13 条 |
| timeline 13 | `checkpoint` | 无参数 | 由 ECL 加载器消费，未在发布数据中出现 |
| timeline 14 | `marker14` | 无参数 | 无副作用的标记指令，`ecldata7.ecl` 中 1 条 |

上表的名字沿用逆向仓库的暂定命名（`SHOOTOFFSETPOLAR` / `BULLETPATTERNMODE134`）。这些 opcode 已写入内置解析器的扩展表，解析真实 ECL 时**不再产生“未知 opcode”警告**，输出中直接显示为：

```text
shoot_offset_polar(%F1, %F0, 0.0f);
bullet_pattern_mode_134(6, 1, 5, 1, 6.0f, 5.0f, %F0, %F1, 4);
marker14();
```

超出已知表的 opcode（例如 136..199）仍会保留为 `ins_<N>` 并给出警告，不会丢失数据。参考仓库也提醒其符号/注释多数由自动逆向生成，200 的数学语义与 201 的无效 `aim_mode` 是静态分析结果；`th06nc-re-data` 还记录了 NC 新增的 4 个 ANM opcode（32..35），目前本工具只处理 ECL，不反汇编 ANM。

### 随包 thecl 与参考输出

用户不一定自备 `thecl.exe`，所以包内随附了兼容 `-x` / `-j` 与 eclmap 的较新 thtk 二进制（`src/th06nc_extractor/vendor/thtk/`：`thecl.exe`、`thtk.dll`、`vcomp140.dll` 及 BSD-2-Clause 许可证 `COPYING.txt`）。查找顺序：

1. 配置项 `thecl_path` / `--thecl`；
2. 环境变量 `THECL_PATH`；
3. 随包版本（Windows）；
4. `PATH` 中的 `thecl.exe` / `thecl`。

运行时会自动生成 `reports/th06.eclm`（也可用 `thecl_map_path` / `--thecl-map` 指定已有 eclmap），对每个 ECL 调用 `thecl -d6 -x -j -m <map> <input.ecl> <output.asm>`，输出到 `.ecl.thecl.asm`。如果 thecl 拒绝地图文件，会自动改用无地图模式重试；外部工具失败只记为提示 / 警告，不影响内置解析结果，也不会导致整个流程失败。关闭方式：`--no-use-thecl`，或在 GUI 中取消“调用 thecl.exe 生成参考输出”。

自动生成的 eclmap 现在包含 `!ins_names` / `!ins_signatures` / `!timeline_ins_names` / `!timeline_ins_signatures`，把 opcode 200 / 201 与 timeline 13 / 14 的名称和签名告诉 thecl。因此随包（或支持 eclmap 签名的）thecl 不再报 `id 200/201/14 was not found`，`.thecl.asm` 中也包含这些指令。较新 thtk 会对 eclmap 的签名段打印一次 `signature validation is not yet implemented`（签名实际已生效），工具会自动把这句无害提示从 `thecl_note` 中过滤掉。若用户手动指定了更老的 thecl（不支持 `-x` / `-j` 或 eclmap 签名），仍会按失败处理并回退到内置解析结果。

## 贴图转换与 FFmpeg

DDS 转 PNG 默认完全原生完成：

- **压缩格式**：`texture2ddecoder` 支持 BC1 / BC3 / BC4 / BC5 / BC6 / BC7（包括 DX10 头以及 `DXT1`、`DXT5`、`ATI1`、`BC4U`、`ATI2`、`BC5U` 等 fourCC）；
- **未压缩格式**：原生解析 32 位 BGRA / RGBA / BGRX / RGBX 与 24 位 BGR / RGB，以及 DX10 对应的未压缩格式，用 Pillow 的 raw 模式直接转换；
- 原生解码后统一转为 RGBA，并以原子方式写入 `textures-png/`。

实测两个版本的全部贴图都是原生格式：

| 版本 | 贴图总数 | DX10 BC7 | 未压缩 32 位 BGRA |
| --- | --- | --- | --- |
| 1.0.6 | 1225 | 1044 | 181 |
| 1.0.8 | 1265 | 1072 | 193 |

因此这两个版本**一次都不会调用 FFmpeg**。FFmpeg 仅作为极少数其他 DDS 格式（包括原生未覆盖的格式或本地解码失败的极端情况）的兜底，不会被一起打进可执行文件，按 `ffmpeg_path` / `FFMPEG_BINARY` / `PATH` 自动查找；找不到时，原生支持的格式仍然正常转换，其他格式会在 `reports/textures.json` 中给出错误。如果你的资源只包含上述格式，可以完全忽略 FFmpeg。

### 转换耗时与多线程

新典 1.0.6 的 1225 张 DDS（1.0.8 为 1265 张）总计约 64 亿像素（1.0.6 含 15 张 8192×8192、147 张 4096×4096，几乎全是 BC7），全量转换单线程约 11 分钟，这是数据规模导致的，不是卡顿；其中单张 8192×8192 解码约 2.6 秒、PNG 编码约 3 秒。`texture_workers` 默认 `0` 表示自动：按 CPU 取 `min(3, max(1, CPU//2))`，最多 3 线程，并限制约 1 GiB 的解码内存预算（8192×8192 单张估算约 805 MiB，会独占预算，避免多张大图同时解码爆内存）。由于 BC7 解码受 GIL 限制，加速主要来自并行的 PNG 编码，实测约 1.2–1.4×；担心影响系统时可设 `texture_workers = 1` / `--texture-workers 1` 关闭多线程。更省时的做法是按需提取：用 `--include "*.dds"` 配合具体资源名，或在 GUI 里只选需要的贴图，或用 `--no-textures` 跳过转换。

## 配置

配置文件默认位于用户配置目录（Windows 下为 `%APPDATA%\th06nc-extractor\config.toml`），环境变量 `TH06NC_CONFIG` 可以覆盖路径。

```powershell
uv run th06nc-extractor config path
uv run th06nc-extractor config show
uv run th06nc-extractor config init
uv run th06nc-extractor config set game_dir "D:\Games\TH06NC" include_patterns "*.ecl,!*.dds" layout package
```

常用配置项：

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `game_dir` | `""` | 游戏目录、EXE、data 目录或 DAT 文件 |
| `output_dir` | `""` | 输出目录；留空为 `<游戏目录>-extracted` |
| `handoff_dir` | `""` | 可选：平铺原始资源的 thunpack 交接目录；留空不导出，需同时启用 `extract_packages` |
| `executable` | `"th06nc.exe"` | 要扫描资源路径的游戏可执行文件名；原典目录会自动识别为 `th06c.exe` |
| `data_dir` | `"data"` | 新典目录内的 DAT 子目录名；原典的 PKGL 直接从游戏根目录读取 |
| `packages` | `[]` | 只处理的资源包名列表；留空为全部 |
| `include_patterns` | `[]` | 资源包含 / 排除规则；留空为全部 |
| `layout` | `"category"` | `category` 按类型分组，`package` 按资源包分组 |
| `extract_packages` | `true` | DAT 解包 |
| `collect_exe_resources` | `true` | 生成 EXE 资源路径清单 |
| `decode_msgpack` | `true` | MessagePack 转 JSON |
| `localization_tables` | `true` | 本地化分语言文件与 ja / zh-CN 对照表 |
| `parse_ecl` | `true` | 内置 ECL 解析 |
| `use_thecl` | `true` | 调用外部 / 随包 thecl.exe 生成参考输出 |
| `convert_bgm` | `true` | 解密 `bgm` / `bgm2` 的 `.opus` 为 `.ogg` |
| `bgm_dirs` | `["bgm", "bgm2"]` | 要扫描的 BGM 子目录（相对 `data` 目录） |
| `embed_bgm_loop_points` | `false` | 可选：读取 `.pos` 循环点并写入 Ogg Opus 的 `LOOPSTART` / `LOOPEND` 标签 |
| `convert_textures` | `true` | DDS 转 PNG |
| `skip_existing_textures` | `true` | 跳过已存在的非空 PNG |
| `texture_workers` | `0` | DDS→PNG 线程数：`0` 自动（最多 3），`1` 关闭多线程，`2`–`16` 指定线程数 |
| `clean_output` | `false` | 运行前清空输出目录（仅限本工具创建的目录） |
| `ffmpeg_path` | `""` | FFmpeg 路径；留空自动查找 |
| `thecl_path` | `""` | thecl.exe 路径；留空优先使用随包版本 |
| `thecl_map_path` | `""` | thecl eclmap 路径；留空自动生成 |
| `category_overrides` | `{}` | 扩展名到分类名的映射，追加 / 覆盖内置分类 |

安全清理：开启 `clean_output` 时，只有带 `.th06nc-output` 标记或已有 `reports/run.json` 的非空目录才允许清空；输出目录也不能是游戏目录或其上级目录。

## 独立可执行文件

```powershell
uv sync --all-groups
uv run --group build python scripts/build_exe.py --clean
```

生成：

- `dist\th06nc-extractor.exe`：控制台版，支持所有 CLI 命令（包括 `gui` 子命令）；
- `dist\th06nc-extractor-gui.exe`：窗口版，直接启动图形界面。

也可以用 `--target cli` 或 `--target gui` 只构建其中一个。PyInstaller 的中间文件在 `build/pyinstaller/` 下。可执行文件已包含 Python 运行时、Tkinter、MessagePack、Zstandard、Pillow、`texture2ddecoder` 以及随包的 thecl 二进制；FFmpeg 仍是可选的格式兜底工具，不随包分发。

构建会先在 `build/pyinstaller/dist/<target>/` 生成，再复制到 `dist/`；如果 `dist/` 里旧的可执行文件正在运行、无法覆盖，新构建会写到同目录的 `th06nc-extractor-gui-new.exe`（或对应的 `*-new` 名称）并给出提示。

## 测试与真实版本验证

```powershell
uv run pytest
```

测试使用临时目录里的合成游戏数据，覆盖配置读写与校验、路径发现、PKGL 解包与筛选、MessagePack / 本地化、BC1 与未压缩 BGRA 贴图转换、BGM 解密、ECL 解析（含 NC 扩展 opcode 200/201/14）、随包 thecl 集成、版本对比（内容哈希 / 元数据 / 翻译结构化差异 / 贴图局部提取并转 PNG）、目录对比与逐行差异（编码识别、行对齐、CSV / JSON 行级差异、DDS / PNG 预览与外部打开）、端到端管线、按需提取、审计（含已知旧路径 `data/etama.anm`）、清理安全、CLI 和 GUI 对话框。

另外已在两个真实版本上抽查验证：

- **1.0.6**（`D:\Code\th06nc`）与 **1.0.8**（Steam 版）：`check`、EXE 清单、7 / 9 个 ECL 的解析（0 条未知警告）与参考输出、MessagePack 与本地化对照表、36 个 BGM 全部解密且 ffprobe 校验通过、全部 1225 / 1265 张贴图原生解码无失败；
- 1.0.8 多出的 `th06sim_v10F.dat`、`ecltutorial.ecl` 与新增资源能正常处理；
- EXE 中只有 `data/etama.anm` 是自 2002 原版起就存在的未使用旧标签（随附 Classic 与新典也只是把它当任务名称保存，实际加载的是 `etama3/etama3_2/etama4.anm`），审计会把它记入 `legacy_unresolved` 而不判为错误；
- `diff` 对比 1.0.6 → 1.0.8 的结果与上文一致，未生成任何解包目录。

## 项目结构

```text
src/th06nc_extractor/
├── __main__.py            # python -m th06nc_extractor
├── cli.py                 # 命令行入口
├── gui.py                 # Tkinter 主界面、滚动容器、资源选择与版本对比对话框
├── diff_gui.py            # 并排逐行 Diff 组件、图片预览与目录对比窗口
├── filediff.py            # 目录对比、文本编码识别、行对齐与资源文本解码
├── config.py              # AppConfig、TOML 读写与校验
├── discovery.py           # 游戏目录 / EXE / DAT 发现
├── pkgl.py                # PKGL 解包（索引 XOR、Zstd、资源筛选）
├── resources.py           # 分类、布局与通配符规则
├── exe_resources.py       # EXE 资源路径提取
├── msgpack_codec.py       # MessagePack -> JSON
├── localization.py        # 分语言文件与 ja / zh-CN 对照表
├── audio.py               # TH06NC BGM .opus -> Ogg Opus
├── diff.py                # 版本对比（内存解压 + SHA-256，局部提取）
├── ecl.py                 # TH06NC ECL 解析、反汇编、thecl 调用
├── textures.py            # DDS 原生解码（BC + 未压缩）与 FFmpeg 兜底
├── audit.py               # 完整性审计
├── pipeline.py            # 统一处理管线与报告
├── errors.py
└── vendor/thtk/           # 随包 thecl.exe / thtk.dll / vcomp140.dll 与 BSD 许可证
scripts/build_exe.py       # PyInstaller 构建脚本
tests/                     # pytest 测试与合成数据生成器
LICENSE                    # MIT 许可证
```

`.gitignore` 已忽略 `data/`、`manual/`、解包输出目录、`build/`、`dist/`、`.workbuddy/` 等本地产物。

## 致谢

- **ZUN / 上海爱丽丝幻乐团**：东方 Project 与《东方红魔乡》系列原作。
- **thtk 作者与贡献者**：DAT / ANM / MSG / ECL 等格式工具，以及随包的 `thecl.exe` / `thtk.dll`（BSD-2-Clause）。
- **th06nc-re-data、thdat-nc 等公开逆向资料与工具的作者**：PKGL 容器、TH06NC 扩展指令与数据结构参考。
- **thunpack**：与本工具互补的通用东方正作素材解包器，handoff 目录格式互相兼容。
- **第三方库**：texture2ddecoder、Pillow、msgpack、zstandard、PyInstaller、uv。

## 免责声明

- 本工具是免费开源的非官方辅助工具，与上海爱丽丝幻乐团、ZUN、Alliance Arts、Steam、任天堂、索尼及各游戏平台无任何关联，也未获其认可或授权。
- 《东方红魔乡》系列的游戏程序、图像、音乐、文本等资源版权归原作者及权利方所有；本仓库与发行附件不包含游戏本体或游戏资源文件，使用时请确保拥有合法购买的游戏副本。
- 工具仅用于个人学习、格式研究、备份以及对自己游戏数据的提取与对比；请勿将提取出的资源用于再分发或其他侵权用途。使用本工具产生的任何后果由使用者自行承担，软件按“现状”提供、不附带任何担保（详见 MIT 许可）。

## 许可证

- 本项目以 [MIT License](LICENSE) 发布，Copyright (c) 2027 VincentDirac。
- 随包附带的 thtk 二进制（`src/th06nc_extractor/vendor/thtk/` 下的 `thecl.exe`、`thtk.dll`、`vcomp140.dll`）版权归 thtk 作者所有，按 BSD-2-Clause 许可分发，详见该目录下的 `COPYING.txt`。
- 第三方 Python 依赖（msgpack、Pillow、texture2ddecoder、zstandard 等）各自遵循其原许可证。

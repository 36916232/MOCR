# MOCR

MOCR 是一个 Windows 桌面截图 OCR / 翻译工具。按下全局快捷键后框选屏幕区域，程序会识别文字，并可使用腾讯云机器翻译把结果翻译成中文。

## 功能

- 全局快捷键截图框选，默认 `F3`
- 本地 OCR 识别，截图内容不需要上传
- 可选腾讯云 OCR，适合进阶场景
- 可选腾讯云机器翻译
- 识别/翻译结果悬浮显示
- 一键复制原文和译文
- 托盘菜单和设置窗口

## 使用方式

### 免安装版

从 Releases 下载 `MOCR_Portable_v1.0.zip`，解压后运行：

```text
MOCR/MOCR.exe
```

不想继续使用时，删除解压出来的 `MOCR` 文件夹即可。

### 从源码运行

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements_lite.txt
python screenlingo_lite.py
```

如需使用本地 OCR，请安装 Tesseract，或在打包目录中放置 `resources/tesseract/tesseract.exe`。

## 腾讯云配置

MOCR 不内置任何腾讯云密钥。开源版本默认没有账号配置。

本地 OCR 可以直接识别文字；如果需要翻译，需要在设置中添加腾讯云翻译账号：

- 腾讯云翻译 `SecretId`
- 腾讯云翻译 `SecretKey`

腾讯云 OCR 是进阶选项，只有选择“腾讯 OCR + 腾讯翻译”时才需要额外开通 OCR 服务。

## 配置文件

运行时配置会保存到用户目录：

```text
%APPDATA%\MOCR\config.json
```

仓库中的 `config.example.json` 仅作为示例，不包含真实密钥。

## 打包

项目使用 PyInstaller 打包。

```powershell
pyinstaller --noconfirm --clean --onedir --windowed --name MOCR --icon logo.ico --add-data "config.example.json;." --add-data "logo.png;." screenlingo_lite.py
```

实际发布时需要确认打包产物中没有个人密钥。

## 隐私说明

- 本地 OCR 模式下，截图识别在本机完成。
- 启用腾讯云翻译时，识别出的文本会发送到腾讯云翻译接口。
- 启用腾讯云 OCR 时，截图图像会发送到腾讯云 OCR 接口。

## 许可证

本项目使用 MIT License。

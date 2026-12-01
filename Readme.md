## QuickReply是什么
QuickReply是一个把常用的话术(包含文本和文件)放在一起，在需要的时候可以直接插入到你的输入框工具

## 在 Windows 上测试和打包

在已激活的 Python 虚拟环境中运行：

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest
python build.py
```

发布时请分发整个 `dist/QuickReply/` 目录。

## 更新版本号

发布新版本时，修改 `config.py` 中的 `APP_VERSION` 并重新打包。主窗口、托盘的「关于快捷回复」和 EXE 属性中的产品版本都会读取这一个值。

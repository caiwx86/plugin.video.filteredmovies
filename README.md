# plugin.video.filteredmovies (海报墙)

Kodi 电影 / 剧集筛选与增强工具插件，适用于 Kodi 19+（CoreELEC / LibreELEC / 各类 Kodi 21 设备）。

## 功能

- 类似在线流媒体平台的电影筛选页面（类型、年份、评分、语言、国家、制片商等）
- 九宫格（T9）拼音搜索，快速定位影片
- 一键切换字幕、音轨与播放倍速
- 自动加载 ISO 格式视频的外部字幕
- 自动补全 / 修正播放列表
- 右键菜单“删除影片”
- 手动记录并自动跳过剧集片头 / 片尾（后台服务）

## 安装

在 Kodi 中依次打开 **插件 → 从 zip 文件安装**，选择 Release 中的
`plugin.video.filteredmovies-<版本>.zip`。

或把以下地址添加为 Kodi 的文件源（文件管理器 → 添加源），之后可通过
**从 zip 文件安装 → 该源** 安装并接收更新：

```
https://raw.githubusercontent.com/caiwx86/plugin.video.filteredmovies/gh-pages/
```

## 自动发布

`.github/workflows/release.yml` 参考 `skin.arctic.fuse.3` 的发布流程：

- 推送到 `main`（或手动触发 `workflow_dispatch`）时自动构建
- 版本号 = `addon.xml` 中的 `version` + 构建序号，例如 `2.1.4.7`
- 生成 `plugin.video.filteredmovies-<version>.zip`，并创建 GitHub Release（附 `addons.xml` / `addons.xml.md5`）
- 同步把 Kodi 文件源仓库发布到 `gh-pages` 分支

发布新版本只需修改 `addon.xml` 中的 `version` 并推送 `main`。

# 上游同步说明

## 结论

| 项目 | 值 |
|---|---|
| 上游仓库 | https://github.com/forbxy/plugin.video.filteredmovies |
| 本仓库 `main` | 上游 master 最新代码（v1.6.2, commit cbf965e）+ 本仓库自有发布工作流 |
| 本地定制版 | CEBOX 上导出的 **2.1.4**，完整保存在分支 `fork-2.1.4`（含其 2 个历史提交） |
| 自动发布 | `.github/workflows/release.yml`：推送 `main` → 构建 `plugin.video.filteredmovies-<addon.xml版本>.<构建号>.zip`，创建 Release 并更新 `gh-pages` 文件源 |

## 为什么不能直接"合并"

CEBOX 上的 2.1.4 不是上游现版，而是一条独立演进的分支：

- 与上游最接近的基线约为 **v1.5.0**（2026-04；与 v1.5.5 相比 139 个文件相同、48 个不同）
- 本地独有：`delete_movie.py`（替代上游 `default_context_menu_hook.py`）、`lib/db.py`、`lib/char_input.py`、
  `media/*.png`、zh_TW 语言包、`Custom_5112/5113/5114`、`Custom_1111_EmptyState`、`Custom_Include_MediaType`、`fm_*` 皮肤素材
- 本地删除了上游的字幕/音轨/倍速弹窗（`Custom_1112/1113/1115/1116`）、`notification_overlay.xml`、
  `lib/media_info.py`、`filter_cache.py`、`library_access.py`、`playlist_library.py`、`sqlite_library.py`、`dev/`
- 上游 1.6.x 重构了 `default.py` / `service.py` / 片库访问层；实测合并（基线 v1.5.5 → upstream/master）会出现
  **13 处冲突**，其中 `default.py`、`t9_helper.py`、`video_library.py` 需要逐项移植并在 Kodi 上验证

因此这里采取"上游为准 + 定制版留档"的方式，而不是把两条血统强行合并。

## 工作区 patch 检验

| 文件 | 内容 | 结论 |
|---|---|---|
| `fix-filteredmovies-integration.patch` | skin.arctic.fuse.3：`font12_title`、`DefaultBackground`、首页 `Home_Filter_Button` | 皮肤补丁，非插件；对当前皮肤工作副本已不适用 |
| `fix-search-merge.patch` | 在 `Custom_1105_Search.xml` 内合并 T9 入口 | 皮肤补丁；与下面一个互斥，已被后续改动取代 |
| `fix-search-direct-launch.patch` | 改为 `Includes_Home.xml` 里的 `Action_SearchEntry` 变量 | 皮肤补丁；当前皮肤已含等价改动 |
| `fork-patches-vs-upstream-92aec199.patch` | 皮肤 fork 对上游的全量 diff（54 文件） | 历史快照 |

插件仓库内**没有**本地 patch 文件；插件侧的"本地改动"就是 `fork-2.1.4` 分支本身。

## 日常操作

**同步上游更新**

```bash
git remote add upstream https://github.com/forbxy/plugin.video.filteredmovies.git  # 仅首次
git fetch upstream
git checkout main
git merge upstream/master        # 如有冲突自行处理
git push                         # 推送后自动发布新版本
```

**回退到本地定制版**

```bash
git push -f origin fork-2.1.4:main
```

**对比两条分支**

```bash
git diff fork-2.1.4 main --stat
```

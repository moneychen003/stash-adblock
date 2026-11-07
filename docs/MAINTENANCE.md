# 维护与发布双端规则

依赖 Python 3.9+、PyYAML、Node.js 22 与 jq 1.7+。只维护共同输入与补丁，目标文件由构建生成。

## 本地构建

```sh
python -m pip install -r requirements.txt
python tools/build.py
python tools/validate.py
python tools/test_dual.py
python tools/test_compiler.py
python tools/test_coverage.py
node tools/test_scripts.cjs
node tools/test_qx_transform.cjs
node tools/test_fmz_video.cjs
node tools/test_media_ad_only.cjs
node tools/test_xiaohongshu.cjs
```

编译器会检查上游快照哈希、政策中的原始行文本、兼容性说明、完整语句台账与旧版覆盖。新上游出现未支持语法或未锁定脚本时直接失败，不能静默丢弃。更新上游需要重新核对政策与依赖。

`tools/build.py` 输出 Stash 覆写、Shadowrocket 模块及各自哈希；`tools/test_dual.py` 验证完整映射。变更版本号后同步更新文档，不用规则数量推算支持／成功 App 数量。

## 自动同步上游

[Sync upstream ad rules](https://github.com/moneychen003/stash-adblock/actions/workflows/sync-upstream.yml) 每天北京时间 08:23 检查 fmz200 的 `rewrite.snippet` 和 AWA 的纯广告规则，也可以手动运行。按文件内容比较，以提交和哈希锁定输入。同一份内容或仅注释等元数据变化不会发布。

小批量精确域名拦截变化可以自动构建和发布，现有审核决定与实测修复会保留。新增脚本、改写、MitM 主机、域名后缀或大批变化留在运行报告和 `upstream-comparison` 差异附件里，等人工审核。两份上游独立判断：一份需要审核时，另一份合格的更新仍可发布。

构建、双端映射、脚本样例、公开数据扫描及远程依赖哈希全部通过才更新 `main` 上的两份订阅，沿用原地址。若构建失败、依赖不可达或 `main` 已有新提交，本次不会覆盖。自动检查不等于手机端广告位回归；Stash 下载新版后才会生效，本地导入的静态覆写不会跟随。

如要暂停，可在 GitHub Actions 停用这个工作流。若需回滚某次规则更新，停用工作流后 `git revert` 对应的 `Sync upstream ad rules:` 提交，再验证两个主订阅地址；否则下次检测可能重新应用同一更新。

## 发布顺序

1. 先检查差异、许可与隐私，得到对应发布授权。
2. 先公开包含自有脚本的提交，再把 `sources/version.json` 的 scripts_revision 固定到该提交。
3. 匿名下载这批脚本，核对本地 SHA-256；将已验证 URL 与哈希记入 `sources/published-scripts.json`，再重建最终产物。未公开脚本的锁记录 http_status 为 null，不能伪称 HTTP 下载通过。
4. 发布最终配置和文档，检查两个主文件及所有引用依赖能匿名下载且哈希一致，确认 CI 通过。
5. 做客户端加载与对应广告位的冷启动回归，注明版本、登录、缓存与实际观察。构建成功不能替代手机验收。

不发布证书、私钥、设备清单、账号、控制密钥、原始抓包、App 安装包或私人网络配置。需要回滚时使用 Git 历史发布版本，并同时恢复相应脚本引用。

固定的 fmz 原始快照保留作者的原始空白，不能为了格式化破坏哈希；`.gitattributes` 仅对该快照关闭空白提示，其他源码与生成文件仍检查差异。

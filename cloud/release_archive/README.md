# 网站历史版本归档

ECS 的 car-archive.path 监听 /srv/car-publish/releases。发布程序持有 .publish.lock，归档程序在同一把锁内筛选候选，并在移出版本前重新核实当前版本、目录身份和清单摘要。保留 /srv/www/car 正在使用的版本和按版本目录修改时间倒序的另四个版本。无法识别的目录不会参与清理。

每版独立打包为 tar.gz，包含完整 car 目录、发布清单和已有的 changes.json。完整回读压缩包及回执，分别校验 SHA-256。失败的版本保留在原目录，检查 journalctl -u car-archive.service 后可用 systemctl start car-archive.service 重试。仅在校验通过后才移出发布目录并清理。OSS 不设自动删除。

- ECS 工具放在 /opt/car-archive，依赖安装在该目录下的 oss_lib，使用 Python 3.11 和 alibabacloud-oss-v2 1.4.2。
- 私有桶 vehicle-gallary 下的 car-publish/v1/releases 和 receipts 分别存放压缩包和回执。独立权限仅允许该前缀的 GetObject 和 PutObject。/etc/car-publish/oss.json 限 root 读取，不打入发布包。
- 本地回执目录为 /var/lib/car-archive，每个版本有一个同名 .json。若需重建回执，从 OSS 的 receipts 下按版本号找到对应摘要，下载并核实后存回本地回执目录。
- 首批日志在 /var/lib/car-archive/first.log。检查 systemctl status car-archive.path 确认监听状态。

## 恢复测试

在 ECS 用 root 运行以下命令，替换版本号并指定一个尚不存在的隔离目录。工具只解包和校验，不切换发布链接。

    cd /opt/car-archive
    python3.11 -B restore.py 2026-11-09_03-1a1cb7ab4ce /var/lib/car-archive/check-first

先核对恢复目录内 release-manifest.json 和当前数据兼容性。正式回滚仍需按网站发布流程执行。

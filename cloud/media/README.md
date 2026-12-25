# ECS 图库与 OSS

线上使用杭州私有桶 vehicle-gallary。服务端走内网 HTTPS，浏览器沿用原带登录鉴权的地址。三个服务分别使用 /etc/<服务名>/oss.json，由 root 管理，仅该服务组有读权限。每个身份只允许自己前缀内的 GetObject 和 PutObject。SDK 为 alibabacloud-oss-v2 1.4.2，安装在 /opt/cover-fits/oss_lib 与 /opt/fit-cloud/oss_lib。product-center 复用前者的 SDK，凭据独立。

| 服务 | 前缀 | 索引 |
| --- | --- | --- |
| cover-fits | cover-fits/v1/ | assets.hash 对应 objects，drawing_files 的两列是 pdf 与 png 的 SHA-256，upload_oss 记录完成包的 archive 哈希 |
| product-center | product-center/v1/ | preview_oss.id 为原图编号，digest 为 preview 的 SHA-256 |
| fit-cloud | fit-cloud/images-v1/ | /etc/fit-cloud/media.json 存放 images 与 compare_site 的文件名映射，数据库新增 previews 和 images 使用 data 内容哈希 |

A2 的 assets/custom-patterns 文件由发布清单定位，ECS 根据清单哈希读取 static 对象。新发布文件首次访问时按清单核验并写入 OSS。完整发布包保留在版本目录中，以便发布工具逐文件校验和回滚。更换对比页同名 WebP 时需先将新图写入 compare_site 并同步更新 media.json 的 SHA-256 映射。

F1 服务源码位于相邻 all_cars_data 的 F1.套车效果图库。更新服务时一并部署 fit_store.py、server.py、cover-fits.conf。产品中心更新时保留 product_store.py 和 product-center.patch 对应的预览读写逻辑。新库先建 preview_oss(id TEXT PRIMARY KEY,digest TEXT)。线上 job 上传分片暂存在 uploads，完成后归档并回读校验，通过后释放文件。归档异常保留分片并记录错误，可用 server.archive_job 重试完成的任务。

2026-12-24 的原路径和摘要在 ECS 的 /opt/cover-fits/oss-cutover-20261224 目录中，index.jsonl 记录 F1 与旧导入包，extra.json 记录车型图。按目录和哈希读取对应对象并校验 SHA-256 可恢复文件。回滚旧代码前，需恢复旧路径和数据库中原来的二进制字段。不要用旧库覆盖现有记录。

清理后验证可用 ECS 留存的 post.sh 在对应服务账号下运行 verify_media.py 和 verify_oss.py。校验使用当前清单、当前版本及各服务现有索引，不改车型或版型关联。

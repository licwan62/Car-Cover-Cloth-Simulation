# 私有 OSS 直连

新版构建将模型清单 compare_models.json 和签名模块 compare_oss.py 放入服务包。GLB 保存在 output/parking/release/compare_site/models，需先将当前清单中的模型上传至私有 OSS，然后再发布服务包。离线版仍使用 garbage-models。线上原始请求路径保持不变。

## 请求流程

1. 站点网关和 fit-cloud 先校验登录。未登录请求不会签发链接。
2. 只有清单中已发布的模型能获得 GET 签名。服务使用阿里云 OSS SDK V2 生成约 60 秒有效的 V4 链接，返回空正文 302，响应为 private, no-store。
3. 浏览器直接从 vehicle-gallary 的杭州公网域名下载。桶的 CORS 规则允许 https://47.118.61.79。浏览器切换到其他域名时需要同步检查来源。签名在有效期内允许持有者读取对应文件，退出登录不会提前撤回已签发的链接。勿记录 Location 或分享网络请求中的签名参数。
4. 未发布车位返回 404。无法签名返回 503。前端仍可切回二维。临时链接过期后重新选择三维视图获取新链接。

## 发布条件

使用独立依赖目录 oss_lib 安装 alibabacloud-oss-v2==1.4.2。签名身份的权限范围仅为 oss:GetObject 与 acs:oss:*:*:vehicle-gallary/fit-cloud/compare/glb-v1/*.glb。凭据不得进入服务包、前端、日志或源码库。更新配置或清单后需要让 Gunicorn 加载新工作进程。

在已配置 ossutil 的工作站运行 python cloud/compare/check_oss_browser.py，通过拦截工作台页面和本地模拟跳转，验证真实 OSS 响应、CORS 和四车渲染。此测试不使用生产登录。发布前检查全部签名和未登录请求，发布后核对线上摘要，再清理旧副本。回退到 v4 需要从保留的本地 v4-local.zip 或私有 OSS 还原 121 个 GLB，再恢复旧的 service.py 并平滑重载。

## 2026-12-22 v5 已上线

签名使用专用 RAM 用户 fit-cloud-glb-reader，策略 FitCloudReadComparisonGLB。配置由 root 管理，/etc/fit-cloud/compare-oss.json 权限为 0640，属组 fit-cloud。无控制台登录。服务目录 /opt/fit-cloud/oss_lib 使用 alibabacloud-oss-v2 1.4.2。线上包 SHA-256 为 df82d87ebe73295b24228e0818f98c77de326dc06e86aee783c38ce0d7eb9a53。部署核对 before-compare-261222/v5.sha256。

验证覆盖全部 121 个对象的 SHA-256 和 CORS，越界请求 403，外部匿名访问服务 401。清理前后用线上代码在独立 Flask 进程中模拟登录，浏览器对 4 辆车真实直连 OSS 均返回 200 并完成渲染。真实登录标签连接超时，未做交互验收。已删除服务目录和临时目录中的 GLB，以及 ECS 上的 v4.zip。工作站 output/parking/release/v4-local.zip 保留完整 v4 回退包，旧服务文件为 before-compare-261222/v4.py。

# **ZenlessZoneZero-OneDragon 隐私政策**

**最后更新日期：** 2026年12月31日

## **引言**

欢迎使用 ZenlessZoneZero-OneDragon（以下简称“本软件”）。我们深知个人信息对您的重要性，并致力于保护您的隐私。本隐私政策旨在说明作为一款开源的游戏自动化工具，我们如何处理您的信息。

请在使用本软件前仔细阅读本政策。使用统计默认关闭，您可以单独决定是否参与。

### **一、收集的信息及使用目的**

为了保证本软件的正常运行和持续优化，我们仅会出于以下目的，收集和使用您的必要信息：

* **运行配置信息**：
  * **信息内容**：您为使用自动化功能而设置的运行参数配置。
  * **使用目的**：用于实现游戏自动登录、执行自动化任务等核心功能。
  * **保存位置**：仅保存在您的本地设备上。
* **可选使用统计**
  * **如何选择**　您可以在「设置 → 脚本环境 → 使用统计（可选）」开启或关闭，也可以在 `config/telemetry.yml` 将顶层 `enabled` 设为 `true` 或 `false`。此设置对同一安装下的所有游戏账号生效。开启后从下一次初始化起生效，关闭后停止发送，包括本次关闭事件。关闭不影响自动化功能。
  * **统计内容**　启动和关闭时分别发送事件名（`event_name`）、随机安装标识（`user_id`）、随机会话标识（`session_id`）、程序版本（`app_version`）、代码提交版本（`commit_version`）、启动器版本（`launcher_version`）、系统平台（`platform`）和 UTC 时间（`timestamp`）。关闭事件还包含本次运行秒数（`session_duration_seconds`）。
  * **标识和用途**　安装标识随机生成，保存在上述本地文件的 `install_id` 中。它可关联同一安装的不同会话，用于统计活跃安装数、版本分布与使用时长。会话标识每次重新生成。这两类事件不包含主机名、游戏账号、密码、配置内容、截图或错误日志。
  * **保存位置与期限**　统计事件由阿里云日志服务（SLS）处理，按本政策最多保留 14 天。关闭开关只影响后续发送，本地安装标识保留。有关已提交数据的请求，请按第七条联系项目维护者。

### **二、信息的共享、转让与公开披露**

我们对您的信息负有保密义务，并承诺不会将您的个人信息出售或出租给任何第三方。除以下情况外，我们不会与任何第三方共享您的个人信息：

1. **获得您的明确同意**：在获取您的明确授权后，我们才会与其他方共享您的信息。
2. **法定情形下的披露**：根据法律法规的规定、司法机关或行政机关的强制性要求，我们可能会对外披露您的信息。
3. **功能所需的服务提供商**　部分功能使用第三方服务，详见文末的“第三方服务列表”。
4. **与游戏服务器通信**：本软件在运行时需要与游戏官方服务器进行通信，相关数据传输将遵循游戏官方的网络及隐私政策。

### **三、您的权利**

根据适用的法律法规，您对自己的个人信息享有以下权利：

* **访问权**：您有权访问我们持有的关于您的个人信息。
* **更正权**：当您发现我们处理的关于您的信息有错误时，您有权要求我们做出更正。
* **删除权**：在特定情形下，您可以向我们提出删除个人信息的请求。
* **撤销同意权**：您可以随时撤回之前授予我们的处理您个人信息的同意。
* **限制处理权**：您有权要求我们限制对您个人信息的处理。

您可以通过第七条所列的联系方式与我们联系，以行使您的上述权利。

### **四、信息安全保障**

我们高度重视您的信息安全，并采取了合理的安全措施来保护您的信息：

* **开源透明**：本软件代码完全开源，您可以随时审查源代码，以验证我们的隐私保护措施。
* **加密措施**：我们对收集的数据采取加密方式进行存储和传输，以防止数据泄露、毁损或丢失。
* **访问控制**：我们部署了严格的访问控制机制，确保只有授权人员才能访问相关信息。

尽管我们已采取上述措施，但请您理解，在网络环境中不存在绝对的安全。如不幸发生个人信息安全事件，我们将按照法律法规的要求，及时向您告知并启动应急预案。

### **五、儿童隐私保护**

本软件不以未成年人为目标用户。我们不会主动收集未成年人的个人信息。如果您是未成年人，请在您的父母或其他监护人的指导下共同阅读并决定是否使用本软件。

### **六、隐私政策的更新**

我们可能会适时修订本隐私政策。当政策发生重大变更时，我们将在项目的GitHub仓库中发布公告。建议您定期查阅，以了解最新的隐私政策。

### **七、联系我们**

如果您对本隐私政策有任何疑问、意见或建议，欢迎通过以下方式与我们联系：

* **GitHub Issues**: [https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon/issues](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon/issues)

### **附：第三方服务列表**

本软件的某些功能可能由第三方SDK或服务提供，以下是相关详情：

1. **代码托管与更新**
   * **服务商**：GitHub, Gitee
   * **目的**：用于代码的托管、版本控制和软件更新。
2. **文件下载加速**
   * **服务商**：ghfast.top
   * **目的**：为中国大陆用户提供GitHub相关文件的代理加速下载服务。
3. **可选使用统计**
   * **服务商**　阿里云日志服务（SLS）
   * **收集信息**　第一条所列启动和关闭事件字段。
   * **目的**　统计活跃安装数、版本分布与使用时长。
   * **隐私政策链接**：[阿里云法律协议及隐私政策](https://terms.aliyun.com/legal-agreement/terms/suit_bu1_ali_cloud/suit_bu1_ali_cloud202112131013_69952.html)

# **ZenlessZoneZero-OneDragon Privacy Policy**

**Last Updated** December 31, 2026

## **Introduction**

Welcome to ZenlessZoneZero-OneDragon (hereinafter referred to as "the Software"). We understand the importance of personal information to you and are committed to protecting your privacy. This Privacy Policy is intended to explain how we, as an open-source game automation tool, handle your information.

Please read this policy before using the Software. Usage statistics are off by default. You can decide separately whether to participate.

### **I. Information We Collect and Its Purpose**

To ensure the proper functioning and continuous optimization of the Software, we will only collect and use your necessary information for the following purposes:

* **Running Configuration Information**:
  * **Information Content**: Operational parameter configurations you set to use automation features.
  * **Purpose of Use**: To implement core functions such as automatic game login and execution of automated tasks.
  * **Storage Location**: Stored only on your local device.
* **Optional usage statistics**
  * In **Settings → Script Environment → Usage statistics (optional)**, turn sharing on or off. You may also set the top-level `enabled` field in `config/telemetry.yml` to `true` or `false`. This setting applies to all game accounts in the installation. Enabling takes effect on the next initialization. Turning it off stops further events, including the current shutdown event. Automation works with sharing turned off.
  * Launch and shutdown events include the event name (`event_name`), random installation ID (`user_id`), random session ID (`session_id`), app version (`app_version`), commit version (`commit_version`), launcher version (`launcher_version`), operating system family (`platform`) and UTC time (`timestamp`). Shutdown events also include the duration of the session in seconds (`session_duration_seconds`).
  * The random installation ID is stored locally as `install_id` in the same file. It links sessions of the same installation to measure active installations, version distribution and usage duration. Each session gets a new ID. Neither event includes your hostname, game account, password, configuration contents, screenshots or error logs.
  * Alibaba Cloud Log Service (SLS) processes these events. This policy limits retention to 14 days. Turning sharing off stops future events and keeps the local installation ID. For requests about previously submitted data, contact the maintainers as described in Section VII.

### **II. Sharing, Transfer, and Public Disclosure of Information**

We are obligated to maintain the confidentiality of your information and promise not to sell or rent your personal information to any third party. We will not share your personal information with any third party, except in the following circumstances:

1. **With Your Explicit Consent**: We will only share your information with other parties after obtaining your explicit authorization.
2. **Disclosure under Legal Requirements**: We may disclose your information as required by laws and regulations, or by mandatory requests from judicial or administrative authorities.
3. **Service providers** Some features use third-party services. See the list at the end of this document.
4. **Communication with Game Servers**: The Software needs to communicate with official game servers during operation. Related data transmission will adhere to the official network and privacy policies of the game.

### **III. Your Rights**

In accordance with applicable laws and regulations, you have the following rights regarding your personal information:

* **Right to Access**: You have the right to access the personal information we hold about you.
* **Right to Rectification**: You have the right to request that we correct any inaccurate information we process about you.
* **Right to Erasure**: Under certain conditions, you may request the deletion of your personal information.
* **Right to Withdraw Consent**: You may withdraw your previously granted consent for us to process your personal information at any time.
* **Right to Restrict Processing**: You have the right to request that we restrict the processing of your personal information.

You may exercise these rights by contacting us through the methods listed in Article VII.

### **IV. Information Security**

We take the security of your information very seriously and have implemented reasonable security measures to protect it:

* **Open-Source Transparency**: The Software's code is fully open-source. You can review the source code at any time to verify our privacy protection measures.
* **Encryption Measures**: We use encryption to store and transmit the data we collect to prevent data leakage, corruption, or loss.
* **Access Control**: We deploy strict access control mechanisms to ensure that only authorized personnel can access relevant information.

Although we have taken these measures, please understand that no system is absolutely secure in an internet environment. In the unfortunate event of a personal information security incident, we will promptly inform you and activate our emergency response plan as required by law.

### **V. Children's Privacy**

The Software is not intended for minors. We do not knowingly collect personal information from minors. If you are a minor, please read and decide whether to use this Software under the guidance of your parents or other guardians.

### **VI. Updates to This Privacy Policy**

We may revise this Privacy Policy from time to time. When significant changes are made to the policy, we will post an announcement in the project's GitHub repository. We recommend that you review it periodically to stay informed about the latest privacy policy.

### **VII. Contact Us**

If you have any questions, comments, or suggestions about this Privacy Policy, please feel free to contact us via:

* **GitHub Issues**: [https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon/issues](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon/issues)

### **Appendix: Third-Party Service List**

Certain features of this Software may be provided by third-party SDKs or services. Details are as follows:

1. **Code Hosting and Updates**
   * **Providers**: GitHub, Gitee
   * **Purpose**: For code hosting, version control, and software updates.
2. **File Download Acceleration**
   * **Provider**: ghfast.top
   * **Purpose**: To provide a proxy download acceleration service for GitHub-related files for users in mainland China.
3. **Optional usage statistics**
   * Alibaba Cloud Log Service (SLS) processes the launch and shutdown fields in Section I.
   * The project uses these events to measure active installations, version distribution and usage duration.
   * **Privacy Policy Link**: [Alibaba Cloud Legal & Privacy Policy](https://terms.aliyun.com/legal-agreement/terms/suit_bu1_ali_cloud/suit_bu1_ali_cloud202112131013_69952.html)

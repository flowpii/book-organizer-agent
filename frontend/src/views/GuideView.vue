<template>
  <div class="guide-grid">
    <div style="display: grid; gap: 18px">
      <section class="card guide-card">
        <h2>📚 功能简介</h2>
        <p>
          BookAgent 是一个多 Agent 版本地图书分类助手：扫描本地目录中的电子书，根据豆瓣读书的图书标签确定分类，
          在根目录下创建类别目录，把图书移动到对应目录；如果一本书有多个标签分类，则复制到每个类别目录下。
        </p>
        <div class="guide-callout">
          架构参考 EduAgent：<strong>Vue 3 SPA → FastAPI（JWT / SSE）→ Orchestrator → LangGraph Agent → MCP 工具
          → SQLite</strong>。整理与问答两个 Agent 由编排器按意图自动路由，整理过程支持人工确认（HitL）与断点恢复。
        </div>
        <h3>典型整理流程</h3>
        <ol>
          <li>在「目录整理」填写本地目录，或直接在「智能问答」发送 <code>整理 D:\Books</code>。</li>
          <li>整理 Agent 扫描支持的电子书文件（epub / pdf / mobi / azw3 / txt 等），解析书名、作者或 ISBN。</li>
          <li>通过 MCP 豆瓣工具查询候选图书与标签，筛选出分类标签（过滤作者、出版社等噪声）。</li>
          <li>生成逐本整理计划：类别目录、单分类移动 / 多标签复制、冲突处理与未匹配处理。</li>
          <li>默认等待你点击「确认执行」后才修改文件；取消则不改动任何文件。</li>
          <li>执行完成后生成整理报告（SQLite + data/reports/*.json + Markdown），可继续追问。</li>
        </ol>
        <h3>多标签处理规则</h3>
        <ul>
          <li><strong>单分类</strong>：移动到对应类别目录。</li>
          <li><strong>多标签</strong>：复制到每个类别目录，复制成功后删除根目录源文件（开启「保留源文件」则只复制）。</li>
          <li><strong>未匹配 / 失败</strong>：默认保留在根目录；可设置回退目录（如「未分类」）。</li>
          <li><strong>同名冲突</strong>：默认自动重命名为 <code>文件名 (1).epub</code>，也可选择跳过或覆盖。</li>
        </ul>
      </section>

      <section class="card guide-card">
        <h2>💬 智能问答示例</h2>
        <p>整理完成后，可以在同一会话里直接提问，问答 Agent 会基于最近一次整理报告回答：</p>
        <ul>
          <li><code>刚才整理了多少本？</code> - 汇总本次整理与执行结果</li>
          <li><code>有哪些分类目录？</code> - 查看分类目录与每个目录下的图书</li>
          <li><code>哪些书没有匹配到分类？</code> - 列出未匹配、无可用标签或失败的图书</li>
          <li><code>为什么《活着》分到这些分类？</code> - 查看豆瓣匹配、标签、筛选依据与目标位置</li>
          <li><code>列出每本书的明细</code> - 逐本分类与执行结果</li>
          <li><code>查看历史报告</code> - 最近的整理报告列表</li>
          <li><code>解读一下本次整理结果</code> - 结构化解读（分布、多标签、未处理项与建议）</li>
          <li><code>整理 D:\Books 并解读</code> - 流水线：先自动整理，再由问答 Agent 解读报告</li>
        </ul>
        <p>
          还可以在「整理报告」详情页点击「基于此报告提问」，跳转后在对话框中继续针对该报告追问。
        </p>
      </section>

      <section class="card guide-card">
        <h2>🧠 报告与历史</h2>
        <ul>
          <li><strong>整理报告</strong>：每次执行生成报告编号（如 <code>rep_xxxxxxxxxxxx</code>），包含统计、分类分布、注意事项与逐本明细。</li>
          <li><strong>历史会话</strong>：保存消息记录、会话记忆与最新报告；打开会话可恢复待确认的整理计划。</li>
          <li><strong>仪表盘</strong>：累计报告数、处理图书数、已分类 / 未匹配 / 失败、移动 / 复制 / 去重与分类目录统计。</li>
        </ul>
      </section>
    </div>

    <div style="display: grid; gap: 18px">
      <section class="card guide-card">
        <h2>⌨️ 自然语言指令与选项</h2>
        <p>在「智能问答」中，可以直接在整理指令后附加选项关键词：</p>
        <table class="option-table">
          <thead>
            <tr>
              <th>说法示例</th>
              <th>效果</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><code>最多2个分类</code> / <code>不限标签数量</code></td>
              <td>限制每本书最多取用的分类标签数（默认 3；不限会使用所有可用分类标签）</td>
            </tr>
            <tr>
              <td><code>按标签顺序</code></td>
              <td>按豆瓣标签原始顺序取前 N 个，而不是智能筛选</td>
            </tr>
            <tr>
              <td><code>保留源文件</code> / <code>不删除源文件</code></td>
              <td>只复制到类别目录，不删除根目录源文件</td>
            </tr>
            <tr>
              <td><code>未匹配的放到未分类</code></td>
              <td>未匹配到分类的图书归入指定回退目录（也支持「放到待分类」等说法）</td>
            </tr>
            <tr>
              <td><code>跳过冲突</code> / <code>覆盖同名文件</code></td>
              <td>目标位置已有同名文件时的处理策略（默认自动重命名）</td>
            </tr>
            <tr>
              <td><code>直接执行</code> / <code>不用确认</code></td>
              <td>跳过人工确认，生成计划后立即执行（流水线「整理并解读」默认直接执行）</td>
            </tr>
            <tr>
              <td><code>刷新缓存</code> / <code>不使用缓存</code></td>
              <td>忽略本地豆瓣查询缓存，重新请求</td>
            </tr>
            <tr>
              <td><code>只处理 pdf,epub</code></td>
              <td>只扫描指定扩展名的文件</td>
            </tr>
          </tbody>
        </table>
        <p>示例：</p>
        <pre><code>整理 "D:\My Books" 最多2个分类 保留源文件 未匹配的放到未分类 跳过冲突
整理 /home/user/books 并解读
为什么《活着》分到这些分类？</code></pre>
      </section>

      <section class="card guide-card">
        <h2>🔌 MCP 工具与接口</h2>
        <p>后端以 JSON-RPC 2.0 暴露两个 MCP 工具服务，Agent 通过统一工具层调用：</p>
        <ul>
          <li><code>douban.search_books</code> - 搜索豆瓣图书候选</li>
          <li><code>douban.get_book_tags</code> - 获取图书标签</li>
          <li><code>douban.lookup_isbn</code> - ISBN 查询</li>
          <li><code>files.resolve_directory</code> / <code>files.scan_books</code> - 目录校验与电子书扫描</li>
          <li><code>files.plan_book</code> / <code>files.execute_book</code> - 单本计划与执行（移动 / 复制 / 冲突处理）</li>
        </ul>
        <p>
          调试端点：<code>GET /mcp</code> 查看工具服务；<code>POST /mcp/files</code>、<code>POST /mcp/douban</code>
          接收 JSON-RPC（<code>initialize</code>、<code>tools/list</code>、<code>tools/call</code>）。
          REST 接口文档见 <code>/docs</code>。
        </p>
      </section>

      <section class="card guide-card">
        <h2>❓ 常见问题</h2>
        <h3>豆瓣请求失败或部分图书匹配不到？</h3>
        <p>
          豆瓣接口可能限流或网络不稳定。单本失败不会中断整次整理，失败原因会写入报告与明细；
          可在稍后重试（默认 3 次重试，可调延迟 / 超时 / 重试次数），或使用「刷新缓存」重新查询。
        </p>
        <h3>为什么多标签图书在根目录的源文件不见了？</h3>
        <p>
          多标签图书会复制到每个类别目录，复制成功后删除源文件，避免根目录留下重复副本；
          如希望保留，请勾选「保留源文件」或在消息中说明「保留源文件」。
        </p>
        <h3>确认前关闭页面会怎样？</h3>
        <p>
          整理计划会以中断（interrupt）形式保留在会话中：重新打开该会话会显示待确认计划，可继续确认或取消。
          发起新的整理请求会覆盖旧的待确认计划。
        </p>
        <h3>没有配置大模型可以使用吗？</h3>
        <p>
          可以。默认使用离线规则完成意图路由、豆瓣分类与报告问答；配置 <code>DEEPSEEK_API_KEY</code>
          后可启用 LLM 增强（问答润色、意图增强等），不影响文件整理主流程。
        </p>
      </section>
    </div>
  </div>
</template>

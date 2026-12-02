/* 极简 markdown 渲染 —— 只认几种安全语法。
 *
 * 为什么需要它：以前模板里是 bubble.innerHTML = 原文，
 *   - 模型吐 **12:00** 就原样显示星号；
 *   - 原文里的 < > 会被浏览器当标签解析（用户输入就成了注入点）。
 * 所以顺序固定：**先转义，再渲染**。谁改这里都别把两句话调过来。
 */
function md(text) {
    let s = String(text == null ? '' : text)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');

    // 代码块先处理，免得里面的 ** 被当成粗体
    s = s.replace(/```[a-zA-Z]*\n?([\s\S]*?)```/g,
        (m, code) => '<pre class="md-code">' + code.replace(/\s+$/, '') + '</pre>');
    s = s.replace(/`([^`\n]+)`/g, '<code class="md-inline">$1</code>');
    s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
    s = s.replace(/^\s*[-•]\s+(.+)$/gm, '<span class="md-li">• $1</span>');
    s = s.replace(/^\s*#{1,6}\s+(.+)$/gm, '<strong class="md-h">$1</strong>');
    return s.replace(/\n/g, '<br>');
}

/**
 * 统一确认框 / 提示框，替代浏览器原生 confirm() / alert()。
 *
 *   await uiConfirm('确定删除吗？', {title: '删除知识', danger: true, confirmText: '删除'})  // true / false
 *   await uiAlert('保存失败', {title: '出错了'})
 *
 * 支持 \n 换行、ESC 取消、点遮罩取消、回车确认；同一时刻只保留一个。
 */
(function () {
    'use strict';

    var current = null;

    function close(result) {
        if (!current) return;
        var el = current.el;
        var resolve = current.resolve;
        current = null;
        document.removeEventListener('keydown', onKey, true);
        el.classList.remove('ui-confirm-show');
        window.setTimeout(function () {
            if (el.parentNode) el.parentNode.removeChild(el);
            resolve(result);
        }, 180);
    }

    function onKey(event) {
        if (event.key === 'Escape') {
            event.preventDefault();
            close(false);
        } else if (event.key === 'Enter') {
            event.preventDefault();
            close(true);
        }
    }

    function open(options) {
        var opts = options || {};
        var single = !!opts.single;
        var danger = !!opts.danger;

        if (current) close(false);

        var mask = document.createElement('div');
        mask.className = 'ui-confirm-mask';

        var card = document.createElement('div');
        card.className = 'ui-confirm-card' + (danger ? ' is-danger' : '');
        card.setAttribute('role', 'dialog');
        card.setAttribute('aria-modal', 'true');

        var icon = document.createElement('div');
        icon.className = 'ui-confirm-icon';
        icon.textContent = opts.icon || (danger ? '!' : '?');

        var title = document.createElement('div');
        title.className = 'ui-confirm-title';
        title.textContent = opts.title || (single ? '提示' : '请确认');

        var msg = document.createElement('div');
        msg.className = 'ui-confirm-msg';
        msg.textContent = opts.message == null ? '' : String(opts.message);

        var actions = document.createElement('div');
        actions.className = 'ui-confirm-actions' + (single ? ' is-single' : '');

        var cancelBtn = null;
        if (!single) {
            cancelBtn = document.createElement('button');
            cancelBtn.type = 'button';
            cancelBtn.className = 'ui-btn ui-btn-ghost';
            cancelBtn.textContent = opts.cancelText || '取消';
            cancelBtn.addEventListener('click', function () { close(false); });
            actions.appendChild(cancelBtn);
        }

        var okBtn = document.createElement('button');
        okBtn.type = 'button';
        okBtn.className = 'ui-btn ' + (danger ? 'ui-btn-danger' : 'ui-btn-primary');
        okBtn.textContent = opts.confirmText || (single ? '知道了' : '确定');
        okBtn.addEventListener('click', function () { close(true); });
        actions.appendChild(okBtn);

        card.appendChild(icon);
        card.appendChild(title);
        if (msg.textContent) card.appendChild(msg);
        card.appendChild(actions);
        mask.appendChild(card);

        // 点遮罩空白处 = 取消（提示框除外，避免误关）
        mask.addEventListener('mousedown', function (event) {
            if (event.target === mask && !single) close(false);
        });

        document.body.appendChild(mask);
        window.requestAnimationFrame(function () {
            mask.classList.add('ui-confirm-show');
            okBtn.focus();
        });
        document.addEventListener('keydown', onKey, true);

        return new Promise(function (resolve) {
            current = { el: mask, resolve: resolve };
        });
    }

    window.uiConfirm = function (message, options) {
        return open(Object.assign({}, options || {}, { message: message, single: false }));
    };

    window.uiAlert = function (message, options) {
        return open(Object.assign({}, options || {}, { message: message, single: true }));
    };
})();

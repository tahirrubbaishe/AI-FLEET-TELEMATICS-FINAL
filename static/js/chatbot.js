// ==========================================
// AI CHATBOT MODULE (chatbot.js)
// ==========================================

let currentChatId = null;
let isGenerating = false;
let abortController = null;

// DOM Elements (Set on load)
let chatPanel, chatTrigger, closeChatBtn, fullscreenChatBtn, chatMessages, userInput, sendBtn, historyList, typingIndicator;

function initChatbotElements() {
    chatPanel = document.getElementById('chat-panel');
    chatTrigger = document.getElementById('chat-trigger');
    closeChatBtn = document.getElementById('close-chat-panel');
    fullscreenChatBtn = document.getElementById('fullscreen-chat');
    chatMessages = document.getElementById('chat-messages');
    userInput = document.getElementById('user-input');
    sendBtn = document.getElementById('send-btn');
    historyList = document.getElementById('history-list');
    typingIndicator = document.getElementById('typing-indicator');
}

// 1. Load Chat History
async function loadChatHistory() {
    if (!authToken || !historyList) return;
    try {
        const response = await fetch('/api/v1/chat/sessions', {
            headers: { 'Authorization': `Bearer ${authToken}` }
        });
        
        // FIX: Agar API 404 de rahi hai (missing route), toh crash na ho
        if (!response.ok) {
            renderHistoryList([]);
            return;
        }
        
        const sessions = await response.json();
        
        // FIX: Agar data array nahi hai, toh map() call na ho
        if (Array.isArray(sessions)) {
            renderHistoryList(sessions);
        } else {
            renderHistoryList([]);
        }
    } catch (err) {
        console.warn("Chat history API not found. Skipping...");
        renderHistoryList([]);
    }
}

// 2. Render History List
function renderHistoryList(sessions) {
    if (!historyList) return;

    if (!sessions || sessions.length === 0) {
        historyList.innerHTML = '<div class="history-empty">No previous chats</div>';
        return;
    }

    const esc = v => String(v ?? '').replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
    historyList.innerHTML = sessions.map(s => {
        const qid = esc(JSON.stringify(String(s.id)));
        const dt = s.updated_at ? new Date(s.updated_at).toLocaleDateString() : '';
        const cnt = Number(s.message_count ?? 0);
        return `
        <div class="history-item ${String(currentChatId) === String(s.id) ? 'active' : ''}" onclick="switchChat(${qid})">
            <i data-lucide="message-square"></i>
            <div class="history-info">
                <span class="history-title">${esc(s.title || 'Untitled Chat')}</span>
                <span class="history-meta">${dt} - ${cnt} msgs</span>
            </div>
            <button class="history-delete-btn" onclick="event.stopPropagation(); deleteChat(${qid})">
                <i data-lucide="trash-2"></i>
            </button>
        </div>`;
    }).join('');
    if (typeof lucide !== 'undefined') lucide.createIcons({ el: historyList });
}

// 3. Switch Chat
async function switchChat(chatId) {
    if (isGenerating) {
        alert("Please wait for the current response to finish or stop it.");
        return;
    }
    currentChatId = chatId;
    chatMessages.innerHTML = '';
    if (typingIndicator) typingIndicator.style.display = 'flex';

    try {
        const response = await fetch(`/api/v1/chat/${chatId}/messages`, {
            headers: { 'Authorization': `Bearer ${authToken}` }
        });
        
        if (!response.ok) throw new Error("Failed to load messages");
        
        const messages = await response.json();
        if (typingIndicator) typingIndicator.style.display = 'none';
        
        if (Array.isArray(messages)) {
            messages.forEach(m => {
                appendMessage(m.role === 'assistant' ? 'bot' : 'user', m.content);
            });
        }
        
        loadChatHistory();
        chatMessages.scrollTop = chatMessages.scrollHeight;
    } catch (err) {
        console.error("Switch chat error:", err);
        if (typingIndicator) typingIndicator.style.display = 'none';
    }
}

// 4. Start New Chat
async function startNewChat() {
    if (isGenerating) stopGeneration();
    currentChatId = null;
    chatMessages.innerHTML = `
        <div class="chat-welcome-state">
            <div class="bot-avatar-glow"><div class="bot-avatar"><i data-lucide="bot"></i></div></div>
            <h2>Fleet Intelligence Assistant</h2>
            <p>Model: Live fleet data - Tables & charts</p>
            <div class="welcome-suggestions">
                <button onclick="fillAndSend('Show all active vehicles')">Show active vehicles</button>
                <button onclick="fillAndSend('Fuel consumption last 24h')">Fuel analysis</button>
                <button onclick="fillAndSend('Any overspeed alerts today?')">Alerts check</button>
            </div>
        </div>
    `;
    if (typeof lucide !== 'undefined') lucide.createIcons({ el: chatMessages });
    loadChatHistory();
}

function fillAndSend(text) {
    userInput.value = text;
    sendMessage();
}

// 5. Delete Chat
async function deleteChat(chatId) {
    if (!confirm("Permanently delete this conversation?")) return;
    try {
        await fetch(`/api/v1/chat/${chatId}`, {
            method: 'DELETE',
            headers: { 'Authorization': `Bearer ${authToken}` }
        });
        if (currentChatId === chatId) startNewChat();
        else loadChatHistory();
    } catch (err) {
        console.error("Delete error:", err);
    }
}

// 6. Stop Generation
function stopGeneration() {
    if (abortController) {
        abortController.abort();
        isGenerating = false;
        if (typingIndicator) typingIndicator.style.display = 'none';
        const stopBtn = document.getElementById('stop-btn');
        if (stopBtn) stopBtn.style.display = 'none';
    }
}

// 7. Append Message to UI
function appendMessage(type, text) {
    const msgDiv = document.createElement('div');
    msgDiv.className = `message ${type === 'user' ? 'user-message' : 'bot-message'}`;
    const content = document.createElement('div');
    content.className = 'message-content';

    let htmlContent = '';
    if (typeof marked !== 'undefined') {
        htmlContent = marked.parse(text);
    } else {
        htmlContent = text.replace(/\n/g, '<br>').replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
    }

    content.innerHTML = htmlContent;
    msgDiv.appendChild(content);
    
    const timeSpan = document.createElement('div');
    timeSpan.className = 'message-time';
    timeSpan.textContent = new Date().toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' });
    msgDiv.appendChild(timeSpan);
    
    chatMessages.appendChild(msgDiv);
    chatMessages.scrollTop = chatMessages.scrollHeight;

    if (typeof lucide !== 'undefined') lucide.createIcons({ el: msgDiv });
}

// 8. Send Message (Streaming)
async function sendMessage() {
    const text = userInput.value.trim();
    if (!text || !authToken || isGenerating) return;

    appendMessage('user', text);
    userInput.value = '';
    isGenerating = true;
    
    if (typingIndicator) typingIndicator.style.display = 'flex';
    chatMessages.scrollTop = chatMessages.scrollHeight;

    const stopBtn = document.getElementById('stop-btn');
    if (stopBtn) stopBtn.style.display = 'flex';

    abortController = new AbortController();

    try {
        const response = await fetch('/api/v1/chat/stream', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${authToken}` },
            body: JSON.stringify({ query: text, chat_id: currentChatId }),
            signal: abortController.signal
        });

        if (!response.ok) throw new Error("Stream connection failed");
        if (typingIndicator) typingIndicator.style.display = 'none';
        
        const botMsgDiv = document.createElement('div');
        botMsgDiv.className = 'message bot-message streaming';
        const botContent = document.createElement('div');
        botContent.className = 'message-content';
        botMsgDiv.appendChild(botContent);
        chatMessages.appendChild(botMsgDiv);

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let fullResponse = "";

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;

            const chunk = decoder.decode(value, { stream: true });
            const lines = chunk.split('\n');
            
            for (const line of lines) {
                if (!line.trim()) continue;
                try {
                    const data = JSON.parse(line);
                    if (data.chat_id) {
                        currentChatId = data.chat_id;
                    } else if (data.token) {
                        fullResponse += data.token;
                        botContent.innerHTML = marked.parse(fullResponse);
                        chatMessages.scrollTop = chatMessages.scrollHeight;
                    }
                } catch (e) {}
            }
        }

        botMsgDiv.classList.remove('streaming');
        isGenerating = false;
        if (stopBtn) stopBtn.style.display = 'none';
        loadChatHistory();

    } catch (err) {
        if (err.name !== 'AbortError') {
            appendMessage('bot', 'Network intelligence node unreachable.');
        }
        isGenerating = false;
        if (typingIndicator) typingIndicator.style.display = 'none';
        if (stopBtn) stopBtn.style.display = 'none';
    }
}

// 9. Initialize Chat UI Controls
document.addEventListener('DOMContentLoaded', () => {
    initChatbotElements();
    
    chatTrigger?.addEventListener('click', () => {
        chatPanel.classList.toggle('collapsed');
        if (!chatPanel.classList.contains('collapsed')) {
            userInput.focus();
            if (chatMessages.children.length === 0) {
                startNewChat();
            }
        }
    });

    closeChatBtn?.addEventListener('click', () => chatPanel.classList.add('collapsed'));

    fullscreenChatBtn?.addEventListener('click', () => {
        chatPanel.classList.toggle('fullscreen');
        const icon = document.querySelector('#fullscreen-chat i');
        if (icon) icon.setAttribute('data-lucide', chatPanel.classList.contains('fullscreen') ? 'minimize-2' : 'maximize-2');
        if (typeof lucide !== 'undefined') lucide.createIcons();
    });

    userInput?.addEventListener('keypress', (e) => {
        if (e.key === 'Enter') sendMessage();
    });
    
    sendBtn?.addEventListener('click', sendMessage);
});

// Exports
window.loadChatHistory = loadChatHistory;
window.startNewChat = startNewChat;
window.switchChat = switchChat;
window.fillAndSend = fillAndSend;
window.stopGeneration = stopGeneration;
window.sendMessage = sendMessage;
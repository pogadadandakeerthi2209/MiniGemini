
const csrfToken = document.querySelector(
    'meta[name="csrf-token"]'
).content;

const chatBox = document.getElementById("chatBox");
const welcome = document.getElementById("welcome");
const input = document.getElementById("userInput");

const sendBtn = document.getElementById("sendBtn");
const stopBtn = document.getElementById("stopBtn");

const historyList = document.getElementById("historyList");
const searchInput = document.getElementById("searchChats");

let activeChatId = null;
let controller = null;
let currentMessages = [];


async function api(url, options = {}) {

    const headers = {
        ...(options.headers || {}),
        "X-CSRFToken": csrfToken
    };

    if (options.body) {
        headers["Content-Type"] = "application/json";
    }

    const response = await fetch(url, {
        ...options,
        headers
    });

    const type = response.headers.get("content-type") || "";

    const data = type.includes("application/json")
        ? await response.json()
        : null;

    if (!response.ok) {
        throw new Error(data?.error || "Request failed.");
    }

    return data;
}


// DISPLAY MARKDOWN SAFELY

function renderContent(element, text) {

    if (window.marked && window.DOMPurify) {

        element.innerHTML = DOMPurify.sanitize(
            marked.parse(text)
        );

    } else {

        element.textContent = text;

    }
}


// ADD MESSAGE

function addMessage(text, role) {

    if (welcome) {
        welcome.hidden = true;
    }

    const wrapper = document.createElement("div");

    wrapper.className = `message ${role}`;

    const icon = document.createElement("div");

    icon.className = "role-icon";

    icon.textContent = role === "user" ? "You" : "✦";

    const content = document.createElement("div");

    content.className = "message-content";

    if (role === "assistant") {

        renderContent(content, text);

    } else {

        content.textContent = text;

    }

    wrapper.append(icon, content);

    chatBox.appendChild(wrapper);

    chatBox.scrollTop = chatBox.scrollHeight;

    return content;
}


// RESET CHAT SCREEN

function resetChatView() {

    chatBox.innerHTML = "";

    if (welcome) {

        chatBox.appendChild(welcome);

        welcome.hidden = false;

    }

    currentMessages = [];
}


// LOAD CHAT HISTORY

async function loadChats() {

    try {

        const chats = await api("/api/chats");

        const term = searchInput.value.trim().toLowerCase();

        historyList.innerHTML = "";

        chats
            .filter(chat =>
                chat.title.toLowerCase().includes(term)
            )
            .forEach(chat => {

                const row = document.createElement("div");

                row.className = "history-item";

                const open = document.createElement("button");

                open.className = "history-open" +
                    (chat.id === activeChatId ? " active" : "");

                open.textContent = chat.title;

                open.title = chat.title;

                open.onclick = () => openChat(chat.id);


                const rename = document.createElement("button");

                rename.className = "history-action";

                rename.textContent = "✎";

                rename.title = "Rename";

                rename.onclick = () =>
                    renameChat(chat.id, chat.title);


                const del = document.createElement("button");

                del.className = "history-action";

                del.textContent = "×";

                del.title = "Delete";

                del.onclick = () => deleteChat(chat.id);


                row.append(open, rename, del);

                historyList.appendChild(row);

            });

    } catch (error) {

        console.error(error);

    }
}


// OPEN EXISTING CHAT

async function openChat(id) {

    try {

        const chat = await api(`/api/chats/${id}`);

        activeChatId = chat.id;

        resetChatView();

        chat.messages.forEach(message => {

            addMessage(message.content, message.role);

            currentMessages.push({
                role: message.role,
                content: message.content
            });

        });

        await loadChats();

    } catch (error) {

        alert(error.message);

    }
}


// CREATE NEW CHAT

async function newChat() {

    try {

        const chat = await api("/api/chats", {
            method: "POST",
            body: JSON.stringify({})
        });

        activeChatId = chat.id;

        resetChatView();

        await loadChats();

        input.focus();

    } catch (error) {

        alert(error.message);

    }
}


// RENAME CHAT

async function renameChat(id, oldTitle) {

    const title = prompt(
        "Enter a new chat name:",
        oldTitle
    );

    if (!title || !title.trim()) {
        return;
    }

    try {

        await api(`/api/chats/${id}`, {
            method: "PATCH",
            body: JSON.stringify({ title })
        });

        await loadChats();

    } catch (error) {

        alert(error.message);

    }
}


// DELETE CHAT

async function deleteChat(id) {

    if (!confirm(
        "Delete this conversation permanently?"
    )) {
        return;
    }

    try {

        await api(`/api/chats/${id}`, {
            method: "DELETE"
        });

        if (activeChatId === id) {

            activeChatId = null;

            resetChatView();

        }

        await loadChats();

    } catch (error) {

        alert(error.message);

    }
}


// SEND MESSAGE TO AI

async function sendMessage() {

    const message = input.value.trim();

    if (!message || controller) {
        return;
    }

    input.value = "";

    input.style.height = "auto";

    addMessage(message, "user");

    currentMessages.push({
        role: "user",
        content: message
    });

    const assistantContent = addMessage(
        "",
        "assistant"
    );

    sendBtn.disabled = true;

    stopBtn.hidden = false;

    controller = new AbortController();

    try {

        const response = await fetch("/api/chat", {

            method: "POST",

            headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": csrfToken
            },

            body: JSON.stringify({
                message: message,
                chat_id: activeChatId
            }),

            signal: controller.signal

        });


        if (!response.ok) {

            let error = "Unable to send message.";

            try {

                error = (
                    await response.json()
                ).error || error;

            } catch {}

            throw new Error(error);

        }


        const reader = response.body.getReader();

        const decoder = new TextDecoder();

        let buffer = "";

        let answer = "";


        while (true) {

            const { value, done } = await reader.read();

            if (done) {
                break;
            }

            buffer += decoder.decode(value, {
                stream: true
            });

            const lines = buffer.split("\n");

            buffer = lines.pop();


            for (const line of lines) {

                if (!line.trim()) {
                    continue;
                }

                const item = JSON.parse(line);

                if (item.error) {
                    throw new Error(item.error);
                }

                if (item.chat_id) {
                    activeChatId = item.chat_id;
                }

                if (item.token) {

                    answer += item.token;

                    renderContent(
                        assistantContent,
                        answer
                    );

                    chatBox.scrollTop = chatBox.scrollHeight;

                }

            }

        }


        if (answer) {

            currentMessages.push({
                role: "assistant",
                content: answer
            });

        }

        await loadChats();


    } catch (error) {

        if (error.name !== "AbortError") {

            assistantContent.textContent =
                `Error: ${error.message}`;

        }

    } finally {

        controller = null;

        sendBtn.disabled = false;

        stopBtn.hidden = true;

        input.focus();

    }

}


// EXPORT CHAT

function exportChat() {

    if (!currentMessages.length) {

        alert("There are no messages to export.");

        return;

    }

    const text = currentMessages.map(message =>

        `${message.role === "user" ? "You" : "MiniGemini"}:\n${message.content}`

    ).join("\n\n--------------------\n\n");


    const blob = new Blob(
        [text],
        { type: "text/plain;charset=utf-8" }
    );

    const url = URL.createObjectURL(blob);

    const link = document.createElement("a");

    link.href = url;

    link.download = "minigemini-chat.txt";

    link.click();

    URL.revokeObjectURL(url);

}


// BUTTON EVENTS

document.getElementById("newChatBtn")
    .addEventListener("click", newChat);


document.getElementById("sendBtn")
    .addEventListener("click", sendMessage);


document.getElementById("stopBtn")
    .addEventListener("click", () => {

        if (controller) {
            controller.abort();
        }

    });


document.getElementById("exportBtn")
    .addEventListener("click", exportChat);


searchInput.addEventListener("input", loadChats);


// ENTER TO SEND

input.addEventListener("keydown", event => {

    if (
        event.key === "Enter" &&
        !event.shiftKey
    ) {

        event.preventDefault();

        sendMessage();

    }

});


// AUTO RESIZE INPUT

input.addEventListener("input", () => {

    input.style.height = "auto";

    input.style.height =
        `${Math.min(input.scrollHeight, 160)}px`;

});


// SUGGESTION BUTTONS

document.querySelectorAll(".suggestion").forEach(button => {

    button.addEventListener("click", () => {

        input.value = button.textContent;

        sendMessage();

    });

});


// INITIALIZE

loadChats();

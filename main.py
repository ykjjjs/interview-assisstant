"""
인터뷰 도우미
브라우저 Web Speech API → SocketIO 텍스트 전송 → Claude AI 답변
PyAudio/SpeechRecognition 불필요 — 서버는 텍스트 수신 + AI 응답만 담당
"""

import sys
import io
import threading
import time
import os

if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

from flask import Flask, render_template
from flask_socketio import SocketIO, emit
from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__, template_folder="templates")
app.config["SECRET_KEY"] = "interview-assistant-2025"
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

client = Anthropic()

# 상태
full_transcript = []
conversation_history = []
pending_buffer = ""
last_speech_time = time.time()
SILENCE_THRESHOLD = 2.5

interview_context = {"role": "", "company": "", "language": "ko"}


def get_system_prompt():
    role = interview_context.get("role", "")
    company = interview_context.get("company", "")
    lang = interview_context.get("language", "ko")
    ctx = ""
    if role or company:
        ctx = f"지원 포지션: {role or '미지정'}"
        if company:
            ctx += f" / 회사: {company}"
    if lang == "en":
        return f"""You are an expert interview coach. {ctx}
Provide for each question:
1. **Key Points** (3-5 bullets)
2. **Sample Answer** (30-60 seconds)
3. **Tips** (one delivery tip)
Be concise and authentic. Respond in English."""
    return f"""당신은 전문 인터뷰 코치입니다. {ctx}
질문마다 다음 형식으로 답변하세요:

**핵심 포인트** (3~5개 불릿)
- 반드시 언급할 내용

**모범 답변**
30~60초 분량의 자연스러운 답변

**팁**
전달 방식 조언 한 가지

간결하고 실용적으로, 한국어로 작성하세요."""


def generate_ai_response(question_text: str):
    conversation_history.append({"role": "user", "content": question_text})
    socketio.emit("ai_thinking", {"question": question_text})
    try:
        response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=1024,
            system=get_system_prompt(),
            messages=conversation_history,
        )
        answer = response.content[0].text
        conversation_history.append({"role": "assistant", "content": answer})
        socketio.emit("ai_response", {
            "question": question_text,
            "answer": answer,
            "timestamp": time.strftime("%H:%M:%S"),
        })
    except Exception as e:
        socketio.emit("status", {"type": "error", "message": f"AI 오류: {e}"})
        if conversation_history and conversation_history[-1]["role"] == "user":
            conversation_history.pop()


# ── Flask 라우트 ──────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


# ── SocketIO 이벤트 ───────────────────────────────────────────

@socketio.on("start_listening")
def on_start(data=None):
    global pending_buffer, last_speech_time
    if data:
        interview_context.update({
            "role": data.get("role", ""),
            "company": data.get("company", ""),
            "language": data.get("language", "ko"),
        })
    pending_buffer = ""
    last_speech_time = time.time()
    emit("status", {"type": "listening", "message": "브라우저 마이크 청취 중..."})


@socketio.on("stop_listening")
def on_stop():
    global pending_buffer
    # 남은 버퍼 처리
    if pending_buffer.strip():
        t = threading.Thread(target=generate_ai_response,
                             args=(pending_buffer.strip(),), daemon=True)
        t.start()
        pending_buffer = ""
    emit("status", {"type": "stopped", "message": "중지됨"})


@socketio.on("transcript_text")
def on_transcript(data):
    """브라우저 Web Speech API에서 확정된 텍스트 수신"""
    global pending_buffer, last_speech_time
    text = data.get("text", "").strip()
    if not text:
        return

    full_transcript.append(text)
    pending_buffer += " " + text
    last_speech_time = time.time()

    socketio.emit("transcript_chunk", {
        "text": text,
        "full": "\n".join(full_transcript),
    })

    # 문장 종료 신호가 오면 AI 응답 생성
    if data.get("trigger_ai", False) and pending_buffer.strip():
        buf = pending_buffer.strip()
        pending_buffer = ""
        threading.Thread(target=generate_ai_response, args=(buf,), daemon=True).start()


@socketio.on("trigger_ai")
def on_trigger_ai():
    """침묵 감지 후 브라우저가 AI 응답 요청"""
    global pending_buffer
    buf = pending_buffer.strip()
    pending_buffer = ""
    if buf:
        threading.Thread(target=generate_ai_response, args=(buf,), daemon=True).start()


@socketio.on("manual_query")
def on_manual_query(data):
    text = data.get("text", "").strip()
    if text:
        full_transcript.append(f"[수동] {text}")
        socketio.emit("transcript_chunk", {
            "text": f"[수동] {text}",
            "full": "\n".join(full_transcript),
        })
        threading.Thread(target=generate_ai_response, args=(text,), daemon=True).start()


@socketio.on("clear_session")
def on_clear():
    global full_transcript, conversation_history, pending_buffer
    full_transcript.clear()
    conversation_history.clear()
    pending_buffer = ""
    emit("session_cleared")


def _print_cloudflare_url():
    import re
    log_path = os.path.join(os.path.dirname(__file__), "tunnel.log")
    for _ in range(20):
        time.sleep(1)
        try:
            with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            m = re.search(r"https://[a-z0-9\-]+\.trycloudflare\.com", content)
            if m:
                print(f"\n{'='*50}\n[Cloudflare URL] {m.group(0)}\n{'='*50}\n")
                return
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        print("[경고] ANTHROPIC_API_KEY 가 없습니다. .env 파일을 확인하세요.")
    else:
        print(f"[OK] API 키 확인됨 ({api_key[:12]}...)")
    print("[시작] http://localhost:5000")
    threading.Thread(target=_print_cloudflare_url, daemon=True).start()
    socketio.run(app, host="0.0.0.0", port=5000, debug=False, allow_unsafe_werkzeug=True)

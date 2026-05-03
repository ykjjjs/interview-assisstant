"""
인터뷰 도우미 - 실시간 통화 내용 텍스트 변환 + AI 답변 제안 시스템
모바일 통화 음성 → PC 마이크 캡처 → 텍스트 변환 → AI 인터뷰 답변 생성
"""

import sys
import io
import threading
import time
import os
import pyaudio

# Windows 한국어 환경 UTF-8 출력 강제
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
from flask import Flask, render_template, jsonify
from flask_socketio import SocketIO, emit
import speech_recognition as sr
from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__, template_folder="templates")
app.config["SECRET_KEY"] = "interview-assistant-2025"
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

client = Anthropic()
recognizer = sr.Recognizer()

# 상태 관리
is_listening = False
full_transcript = []
conversation_history = []
pending_buffer = ""
last_speech_time = time.time()
listen_thread = None
selected_device_index = None  # None = 기본 마이크

# 침묵 감지 후 AI 응답 생성까지 대기 시간 (초)
SILENCE_THRESHOLD = 2.5

# 인터뷰 컨텍스트 (사용자가 UI에서 설정)
interview_context = {
    "role": "",
    "company": "",
    "language": "ko",
}


def get_system_prompt():
    role = interview_context.get("role", "")
    company = interview_context.get("company", "")
    lang = interview_context.get("language", "ko")

    context_line = ""
    if role or company:
        context_line = f"지원 포지션: {role or '미지정'}"
        if company:
            context_line += f" / 회사: {company}"

    if lang == "en":
        return f"""You are an expert interview coach. {context_line}
When you receive interview questions or statements, provide:
1. **Key Points** (3-5 bullet points) — what to cover in your answer
2. **Sample Answer** — a natural, professional answer you can say in 30-60 seconds
3. **Tips** — one quick tip on delivery or content

Keep answers concise and authentic. Respond in English."""
    else:
        return f"""당신은 전문 인터뷰 코치입니다. {context_line}
인터뷰 질문이나 발언을 받으면 다음 형식으로 답변을 제안하세요:

**📌 핵심 포인트** (3~5개 불릿)
- 답변에서 반드시 언급할 내용

**💬 모범 답변**
자연스럽고 전문적인 30~60초 분량의 답변

**💡 팁**
전달 방식이나 내용에 대한 빠른 조언 한 가지

간결하고 실용적으로 작성하세요. 한국어로 답변하세요."""


def get_audio_devices():
    """사용 가능한 오디오 입력 디바이스 목록 반환"""
    pa = pyaudio.PyAudio()
    devices = []
    for i in range(pa.get_device_count()):
        info = pa.get_device_info_by_index(i)
        if info["maxInputChannels"] > 0:
            devices.append({
                "index": i,
                "name": info["name"],
                "is_voicemeeter": "voicemeeter" in info["name"].lower() or "vb-audio" in info["name"].lower(),
            })
    pa.terminate()
    return devices


def transcribe_loop():
    """백그라운드 스레드: 마이크 입력 → 텍스트 변환"""
    global is_listening, pending_buffer, last_speech_time

    lang_code = "ko-KR" if interview_context.get("language", "ko") == "ko" else "en-US"

    try:
        mic = sr.Microphone(device_index=selected_device_index)
        with mic as source:
            recognizer.adjust_for_ambient_noise(source, duration=1.0)
        device_name = "기본 마이크"
        if selected_device_index is not None:
            devs = get_audio_devices()
            match = next((d for d in devs if d["index"] == selected_device_index), None)
            if match:
                device_name = match["name"]
        socketio.emit("status", {"type": "ready", "message": f"🎤 [{device_name}] 준비 완료. 통화를 시작하세요."})
    except Exception as e:
        socketio.emit("status", {"type": "error", "message": f"마이크 오류: {e}"})
        is_listening = False
        return

    while is_listening:
        try:
            with sr.Microphone(device_index=selected_device_index) as source:
                audio = recognizer.listen(source, timeout=1.0, phrase_time_limit=12)

            try:
                text = recognizer.recognize_google(audio, language=lang_code)
                if text.strip():
                    full_transcript.append(text)
                    pending_buffer += " " + text
                    last_speech_time = time.time()
                    socketio.emit("transcript_chunk", {
                        "text": text,
                        "full": "\n".join(full_transcript),
                    })

            except sr.UnknownValueError:
                # 침묵 구간 — 버퍼에 내용이 있으면 AI 응답 생성 트리거 확인
                if pending_buffer.strip() and (time.time() - last_speech_time) >= SILENCE_THRESHOLD:
                    _trigger_response()

            except sr.RequestError as e:
                socketio.emit("status", {"type": "error", "message": f"음성인식 서비스 오류: {e}"})

        except sr.WaitTimeoutError:
            if pending_buffer.strip() and (time.time() - last_speech_time) >= SILENCE_THRESHOLD:
                _trigger_response()
        except Exception as e:
            if is_listening:
                socketio.emit("status", {"type": "error", "message": f"캡처 오류: {e}"})
            break

    socketio.emit("status", {"type": "stopped", "message": "⏹ 녹음 중지됨"})


def _trigger_response():
    """침묵 감지 시 AI 응답 생성 (별도 스레드)"""
    global pending_buffer
    text_to_process = pending_buffer.strip()
    pending_buffer = ""
    if text_to_process:
        t = threading.Thread(target=generate_ai_response, args=(text_to_process,), daemon=True)
        t.start()


def generate_ai_response(question_text: str):
    """Claude API로 인터뷰 답변 제안 생성"""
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
        socketio.emit("status", {"type": "error", "message": f"AI 응답 오류: {e}"})
        # 실패 시 대화 기록에서 마지막 user 항목 제거
        if conversation_history and conversation_history[-1]["role"] == "user":
            conversation_history.pop()


# ── Flask 라우트 ──────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/devices")
def api_devices():
    return jsonify(get_audio_devices())


# ── SocketIO 이벤트 ───────────────────────────────────────────

@socketio.on("set_device")
def on_set_device(data):
    global selected_device_index
    idx = data.get("index")
    selected_device_index = int(idx) if idx is not None else None
    devs = get_audio_devices()
    name = next((d["name"] for d in devs if d["index"] == selected_device_index), "기본 마이크")
    emit("status", {"type": "info", "message": f"🎛 입력 디바이스 선택됨: {name}"})


@socketio.on("start_listening")
def on_start(data=None):
    global is_listening, listen_thread, pending_buffer
    if is_listening:
        return
    if data:
        interview_context.update({
            "role": data.get("role", ""),
            "company": data.get("company", ""),
            "language": data.get("language", "ko"),
        })
    is_listening = True
    pending_buffer = ""
    listen_thread = threading.Thread(target=transcribe_loop, daemon=True)
    listen_thread.start()
    emit("status", {"type": "listening", "message": "🔴 실시간 청취 중..."})


@socketio.on("stop_listening")
def on_stop():
    global is_listening
    is_listening = False
    emit("status", {"type": "stopped", "message": "⏹ 중지됨"})


@socketio.on("manual_query")
def on_manual_query(data):
    """수동 텍스트 입력으로 AI 응답 요청"""
    text = data.get("text", "").strip()
    if text:
        full_transcript.append(f"[수동] {text}")
        socketio.emit("transcript_chunk", {
            "text": f"[수동] {text}",
            "full": "\n".join(full_transcript),
        })
        t = threading.Thread(target=generate_ai_response, args=(text,), daemon=True)
        t.start()


@socketio.on("clear_session")
def on_clear():
    global full_transcript, conversation_history, pending_buffer
    full_transcript.clear()
    conversation_history.clear()
    pending_buffer = ""
    emit("session_cleared")


@socketio.on("update_context")
def on_update_context(data):
    interview_context.update(data)
    emit("status", {"type": "info", "message": f"컨텍스트 업데이트: {data.get('role', '')} @ {data.get('company', '')}"})


def _print_cloudflare_url():
    """tunnel.log 에서 Cloudflare URL을 찾아 출력"""
    import re, time
    log_path = os.path.join(os.path.dirname(__file__), "tunnel.log")
    for _ in range(20):
        time.sleep(1)
        try:
            with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            match = re.search(r"https://[a-z0-9\-]+\.trycloudflare\.com", content)
            if match:
                url = match.group(0)
                print(f"\n{'='*50}")
                print(f"[Cloudflare URL] {url}")
                print(f"{'='*50}\n")
                return
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        print("[경고] ANTHROPIC_API_KEY 가 설정되지 않았습니다.")
        print("  .env 파일에 ANTHROPIC_API_KEY=sk-ant-... 를 추가하세요.\n")
    else:
        print(f"[OK] Anthropic API 키 확인됨 ({api_key[:12]}...)")

    print("[시작] 인터뷰 도우미 서버 실행 중")
    print("[로컬] http://localhost:5000")

    # Cloudflare URL 감지 (백그라운드)
    t = threading.Thread(target=_print_cloudflare_url, daemon=True)
    t.start()

    socketio.run(app, host="0.0.0.0", port=5000, debug=False, allow_unsafe_werkzeug=True)

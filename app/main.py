import os
import subprocess
import tempfile
import json
import httpx
from fastapi import FastAPI, UploadFile, File, Body
from dotenv import load_dotenv
from openai import OpenAI
import base64
from fastapi import Request, Header
from fastapi.responses import Response
import struct
import ctypes
import ctypes.util
from fastapi.responses import JSONResponse
from groq import Groq

load_dotenv()
app = FastAPI()
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))
WHISPER_CLI = os.getenv("WHISPER_CLI_PATH")
WHISPER_MODEL = os.getenv("WHISPER_MODEL_PATH")
LARAVEL_BASE_URL = os.getenv("LARAVEL_BASE_URL", "https://micra.earth")
CHARACTER_ID = int(os.getenv("CHARACTER_ID", "1"))

def get_prompt() -> str:
    try:
        r = httpx.get(f"{LARAVEL_BASE_URL}/api/characters/{CHARACTER_ID}/prompt", verify=False, timeout=5)
        if r.status_code == 200:
            return r.json()["prompt"]
    except Exception as e:
        print(f"[WARN] Failed to fetch prompt from Laravel: {e}")
    return open("app/prompt.txt").read()

def save_log(player_uuid, character_id, user_text, reply_text):
    try:
        httpx.post(
            f"{LARAVEL_BASE_URL}/api/conversation-logs",
            json={
                "player_uuid": player_uuid,
                "character_id": character_id,
                "user_text": user_text,
                "reply_text": reply_text,
            },
            verify=False,
            timeout=5
        )
    except Exception as e:
        print(f"[WARN] Failed to save log: {e}")

def transcribe(audio_path: str) -> str:
    with open(audio_path, "rb") as f:
        result = groq_client.audio.transcriptions.create(
            model="whisper-large-v3",
            file=f,
            language="en"
        )
    return result.text.strip()

#def transcribe(audio_path: str) -> str:
#    result = subprocess.run(
#        [WHISPER_CLI, "-m", WHISPER_MODEL, "-f", audio_path, "--no-timestamps", "-otxt"],
#        capture_output=True, text=True
#    )
#    txt_path = audio_path + ".txt"
#    if os.path.exists(txt_path):
#        with open(txt_path, "r") as f:
#            return f.read().strip()
#    return result.stdout.strip()

def chat(user_text: str, history: list) -> str:
    system_prompt = get_prompt()
    messages = [{"role": "system", "content": system_prompt}]
    messages += history
    messages.append({"role": "user", "content": user_text})
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=messages
    )
    return response.choices[0].message.content

@app.post("/voice")
async def voice(file: UploadFile = File(...), history: str = "[]"):
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(await file.read())
        tmp_path = tmp.name
    user_text = transcribe(tmp_path)
    history_list = json.loads(history)
    reply_text = chat(user_text, history_list)
    speech = client.audio.speech.create(
        model="tts-1",
        voice="onyx",
        input=reply_text
    )
    out_path = wav_path + "_reply.mp3"
    speech.stream_to_file(out_path)
    save_log(None, CHARACTER_ID, user_text, reply_text)
    return {
        "user_text": user_text,
        "reply_text": reply_text,
        "audio_url": f"/audio/{os.path.basename(out_path)}"
    }

@app.post("/chat")
async def chat_text(payload: dict = Body(...)):
    user_text = payload.get("text", "")
    player_uuid = payload.get("player_uuid", None)
    history = payload.get("history", [])
    reply_text = chat(user_text, history)
    save_log(player_uuid, CHARACTER_ID, user_text, reply_text)
    return {
        "user_text": user_text,
        "reply_text": reply_text
    }

@app.post("/web-voice")
async def web_voice(file: UploadFile = File(...), player_uuid: str = "", history: str = "[]"):
    with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
        tmp.write(await file.read())
        webm_path = tmp.name
    wav_path = webm_path + ".wav"
    subprocess.run(["ffmpeg", "-y", "-i", webm_path, "-ar", "16000", "-ac", "1", wav_path],
                   capture_output=True)
    os.unlink(webm_path)
    user_text = transcribe(wav_path)

    history_list = json.loads(history)
    reply_text = chat(user_text, history_list)
    speech = client.audio.speech.create(
        model="tts-1",
        voice="onyx",
        input=reply_text
    )
    out_path = wav_path + "_reply.mp3"
    speech.stream_to_file(out_path)
    with open(out_path, "rb") as f:
        audio_b64 = base64.b64encode(f.read()).decode()
    os.unlink(wav_path)
    os.unlink(out_path)
    save_log(player_uuid or None, CHARACTER_ID, user_text, reply_text)
    return JSONResponse({
        "user_text": user_text,
        "reply_text": reply_text,
        "audio_base64": audio_b64
    })
@app.post("/mc-voice")
async def mc_voice(request: Request, x_player_uuid: str = Header(default="")):
    import time
    t0 = time.time()
    raw = await request.body()
    if len(raw) == 0:
        return JSONResponse({"error": "empty body"}, status_code=400)

    # Opusフレームをデコード
    opus_lib_path = ctypes.util.find_library("opus")
    opus = ctypes.cdll.LoadLibrary(opus_lib_path)

    SAMPLE_RATE = 48000
    CHANNELS = 1
    FRAME_SIZE = 960  # 20ms at 48kHz

    # デコーダ作成
    err = ctypes.c_int(0)
    # ctypes 関数シグネチャ定義
    opus.opus_decoder_create.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    opus.opus_decoder_create.restype = ctypes.c_void_p
    opus.opus_decode.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int32, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_int]
    opus.opus_decode.restype = ctypes.c_int
    opus.opus_decoder_destroy.argtypes = [ctypes.c_void_p]
    opus.opus_decoder_destroy.restype = None

    decoder = opus.opus_decoder_create(SAMPLE_RATE, CHANNELS, ctypes.byref(err))

    pcm_all = bytearray()
    offset = 0
    while offset + 4 <= len(raw):
        frame_len = struct.unpack('<I', raw[offset:offset+4])[0]
        offset += 4
        if offset + frame_len > len(raw):
            break
        frame_data = raw[offset:offset+frame_len]
        offset += frame_len

        pcm_buf = (ctypes.c_short * FRAME_SIZE)()
        decoded = opus.opus_decode(
            decoder,
            frame_data, len(frame_data),
            pcm_buf, FRAME_SIZE, 0
        )
        if decoded > 0:
            pcm_all.extend(bytes(pcm_buf)[:decoded * 2])

    opus.opus_decoder_destroy(decoder)

    # PCM → WAVファイル
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        import wave
        with wave.open(tmp.name, 'wb') as wf:
            wf.setnchannels(CHANNELS)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(bytes(pcm_all))
        wav_path = tmp.name

    # 16kHz に変換 (whisper用)
    wav16_path = wav_path + "_16k.wav"
    subprocess.run(["ffmpeg", "-y", "-i", wav_path, "-ar", "16000", "-ac", "1", wav16_path],
                   capture_output=True)

    print(f"[TIMING] decode+ffmpeg: {time.time()-t0:.2f}s")
    user_text = transcribe(wav16_path)
    print(f"[TIMING] whisper: {time.time()-t0:.2f}s")
    player_uuid = x_player_uuid or None
    history_list = []

    if player_uuid:
        try:
            r = httpx.get(f"{LARAVEL_BASE_URL}/api/conversation-logs/{player_uuid}/history",
                          verify=False, timeout=5)
            if r.status_code == 200:
                history_list = r.json()
        except Exception as e:
            print(f"[WARN] History fetch failed: {e}")

    reply_text = chat(user_text, history_list)
    print(f"[TIMING] chat: {time.time()-t0:.2f}s")
    speech = client.audio.speech.create(
        model="tts-1",
        voice="onyx",
        input=reply_text,
        response_format="pcm"
    )

    audio_bytes = speech.read()
    print(f"[TIMING] tts: {time.time()-t0:.2f}s")
    
    save_log(player_uuid, CHARACTER_ID, user_text, reply_text)

    # 和訳生成
    japanese_text = ""
    if reply_text:
        try:
            tr = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "Translate the following English to natural Japanese. Output only the translation."},
                    {"role": "user", "content": reply_text}
                ]
            )
            japanese_text = tr.choices[0].message.content.strip()
        except Exception as e:
            print(f"[WARN] Translation failed: {e}")

    # クリーンアップ
    for p in [wav_path, wav16_path]:
        if os.path.exists(p):
            os.unlink(p)

    audio_b64 = base64.b64encode(audio_bytes).decode()
    return JSONResponse({
        "audio_base64": audio_b64,
        "user_text": user_text,
        "english": reply_text,
        "japanese": japanese_text
    })

@app.get("/health")
def health():
    return {"status": "ok"}

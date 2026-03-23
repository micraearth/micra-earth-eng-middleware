import os
import subprocess
import tempfile
from fastapi import FastAPI, UploadFile, File
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

app = FastAPI()
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

WHISPER_CLI = os.getenv("WHISPER_CLI_PATH")
WHISPER_MODEL = os.getenv("WHISPER_MODEL_PATH")


def transcribe(audio_path: str) -> str:
    result = subprocess.run(
        [WHISPER_CLI, "-m", WHISPER_MODEL, "-f", audio_path, "--no-timestamps", "-otxt"],
        capture_output=True, text=True
    )
    txt_path = audio_path + ".txt"
    if os.path.exists(txt_path):
        with open(txt_path, "r") as f:
            return f.read().strip()
    return result.stdout.strip()


def chat(user_text: str, history: list) -> str:
    system_prompt = open("app/prompt.txt").read()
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
    import json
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
    out_path = tmp_path + "_reply.mp3"
    speech.stream_to_file(out_path)

    return {
        "user_text": user_text,
        "reply_text": reply_text,
        "audio_url": f"/audio/{os.path.basename(out_path)}"
    }


@app.get("/health")
def health():
    return {"status": "ok"}

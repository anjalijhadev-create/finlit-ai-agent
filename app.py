import os
import re
import time
import requests
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

def get_secret(key: str) -> str:
    """Read from local .env or Streamlit Cloud Secrets."""
    return os.getenv(key) or st.secrets.get(key, "")

IBM_API_KEY = get_secret("IBM_API_KEY")
ORCHESTRATE_URL = get_secret("ORCHESTRATE_URL").rstrip("/")
AGENT_UUID = get_secret("AGENT_UUID")

# Input guardrail: block sensitive financial credentials before sending to LLM
SENSITIVE_PATTERNS = [
    (r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b", "Aadhaar-like 12-digit number"),
    (r"\b\d{13,19}\b", "card or bank account number"),
    (r"(?i)\b(otp|upi pin|atm pin|cvv|password)\s*[:=]?\s*\d{3,6}\b", "PIN/OTP/CVV"),
]

def check_input_guardrail(text: str) -> str | None:
    for pattern, label in SENSITIVE_PATTERNS:
        if re.search(pattern, text):
            return (
                f"⚠️ **Security Guardrail Triggered:** Please do not share your {label} here. "
                "Never share OTPs, UPI PINs, CVVs, or account numbers with any app or person."
            )
    return None

@st.cache_data(ttl=2700)
def get_iam_token(api_key: str) -> str:
    resp = requests.post(
        "https://iam.cloud.ibm.com/identity/token",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={
            "grant_type": "urn:ibm:params:oauth:grant-type:apikey",
            "apikey": api_key,
        },
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"IAM Auth HTTP {resp.status_code}: {resp.text}")
    return resp.json()["access_token"]

@st.cache_data(ttl=1800)
def get_live_environment_id(orchestrate_url: str, agent_uuid: str, api_key: str) -> str | None:
    token = get_iam_token(api_key)
    url = f"{orchestrate_url}/v1/orchestrate/agents/{agent_uuid}/environment"
    resp = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=20)
    if resp.ok:
        envs = resp.json()
        if isinstance(envs, list):
            for env in envs:
                if str(env.get("name", "")).lower() == "live":
                    return env.get("id")
            if envs:
                return envs[0].get("id")
    return None

def _content_to_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("text"):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return ""

def extract_reply_text(data: dict) -> str | None:
    if "result" in data and isinstance(data["result"], dict):
        msg = data["result"].get("data", {}).get("message", {})
        if isinstance(msg, dict):
            text = _content_to_text(msg.get("content"))
            if text:
                return text
    if "choices" in data and data["choices"]:
        text = _content_to_text(data["choices"][0].get("message", {}).get("content"))
        if text:
            return text
    if "message" in data and isinstance(data["message"], dict):
        text = _content_to_text(data["message"].get("content"))
        if text:
            return text
    return None

def get_latest_assistant_message(thread_id: str, headers: dict) -> str | None:
    url = f"{ORCHESTRATE_URL}/v1/orchestrate/threads/{thread_id}/messages"
    resp = requests.get(url, headers=headers, timeout=20)
    if not resp.ok:
        return None
    payload = resp.json()
    messages = payload if isinstance(payload, list) else payload.get("data", payload.get("messages", []))
    for msg in reversed(messages):
        if msg.get("role") == "assistant":
            text = _content_to_text(msg.get("content"))
            if text:
                return text
    return None

def ask_orchestrate_agent(prompt: str, thread_id: str | None = None) -> tuple[str, str | None]:
    token = get_iam_token(IBM_API_KEY)
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    env_id = get_live_environment_id(ORCHESTRATE_URL, AGENT_UUID, IBM_API_KEY)

    payload = {
        "agent_id": AGENT_UUID,
        "message": {"role": "user", "content": prompt},
    }
    if env_id:
        payload["environment_id"] = env_id
    if thread_id:
        payload["thread_id"] = thread_id

    run_url = f"{ORCHESTRATE_URL}/v1/orchestrate/runs"
    resp = requests.post(run_url, headers=headers, json=payload, timeout=45)
    if not resp.ok:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text}")

    data = resp.json()
    new_thread_id = data.get("thread_id", thread_id)
    run_id = data.get("run_id") or data.get("id")

    reply = extract_reply_text(data)
    if reply:
        return reply, new_thread_id

    # Poll run status until completed, then read the reply
    if run_id:
        for _ in range(25):
            time.sleep(1.5)
            poll = requests.get(f"{run_url}/{run_id}", headers=headers, timeout=20)
            if poll.ok:
                poll_data = poll.json()
                reply = extract_reply_text(poll_data)
                if reply:
                    return reply, new_thread_id
                if poll_data.get("status") in ("completed", "failed", "cancelled", "expired"):
                    if poll_data.get("status") != "completed":
                        raise RuntimeError(f"Run {poll_data.get('status')}: {poll_data}")
                    break

    if new_thread_id:
        reply = get_latest_assistant_message(new_thread_id, headers)
        if reply:
            return reply, new_thread_id

    raise RuntimeError(f"No assistant reply found yet. Raw response: {data}")

# --- Streamlit UI (No official IBM logo included) ---
st.set_page_config(page_title="FinLit Sahayak", page_icon="💸", layout="centered")
st.title("💸 FinLit Sahayak")
st.caption("Multilingual Digital Financial Literacy Assistant • Powered by IBM watsonx Orchestrate")

with st.sidebar:
    st.subheader("Quick Topics")
    sample_prompts = [
        "How do I stay safe from UPI QR code scams?",
        "What should I do if I get scammed online?",
        "Explain the 50/30/20 budgeting rule in simple words.",
        "What is a safe way to check if a loan app is genuine?",
    ]
    for q in sample_prompts:
        if st.button(q, use_container_width=True):
            st.session_state["pending_prompt"] = q

    st.divider()
    st.info(
        "**Safety Reminder:** Never enter OTPs, UPI PINs, CVVs, or Aadhaar numbers. "
        "For cyber fraud in India, call **1930** or visit **cybercrime.gov.in**."
    )

if "messages" not in st.session_state:
    st.session_state.messages = [
        {
            "role": "assistant",
            "content": "Namaste! Ask me anything about UPI safety, avoiding online scams, budgeting, or safe loans in English or your preferred language.",
        }
    ]
if "thread_id" not in st.session_state:
    st.session_state.thread_id = None

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

user_input = st.chat_input("Ask a financial literacy question...")
if "pending_prompt" in st.session_state:
    user_input = st.session_state.pop("pending_prompt")

if user_input:
    st.session_state.messages.append({"role": "user", "content": user_input})
    with st.chat_message("user"):
        st.markdown(user_input)

    with st.chat_message("assistant"):
        guardrail_warning = check_input_guardrail(user_input)
        if guardrail_warning:
            reply = guardrail_warning
        elif not (IBM_API_KEY and ORCHESTRATE_URL and AGENT_UUID):
            reply = "⚠️ Missing IBM Cloud credentials. Please check your `.env` or Streamlit Secrets."
        else:
            with st.spinner("Thinking..."):
                try:
                    reply, st.session_state.thread_id = ask_orchestrate_agent(
                        user_input, st.session_state.thread_id
                    )
                except Exception as exc:
                    reply = f"❌ Could not reach watsonx Orchestrate: `{exc}`"

        st.markdown(reply)
    st.session_state.messages.append({"role": "assistant", "content": reply})
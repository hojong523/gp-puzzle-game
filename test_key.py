import os
from dotenv import load_dotenv
from openai import OpenAI

# .env 환경 변수 로드
load_dotenv()

api_key = os.getenv("OPENAI_API_KEY")
print(f"로드된 API 키 앞자리: {api_key[:10] if api_key else '키를 찾을 수 없음'}...")

client = OpenAI(api_key=api_key)

try:
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "ping"}],
        max_tokens=5
    )
    print("API 연결 성공! 응답:", response.choices[0].message.content)
except Exception as e:
    print("API 연결 실패. 에러 내용:", e)
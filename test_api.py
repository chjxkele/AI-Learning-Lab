
import os
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

client = OpenAI(
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    base_url=os.getenv("DEEPSEEK_BASE_URL"),
    timeout=30,
    max_retries=1
)

try:
    response = client.chat.completions.create(
        model=os.getenv("DEEPSEEK_MODEL"),
        messages=[
            {
                "role": "system",
                "content": "你是一名耐心的学习助手。"
            },
            {
                "role": "user",
                "content": "请用一句话解释什么是最小二乘法。"
            }
        ],
        max_tokens=500
    )

    print("API连接成功！")
    print("模型回答：")
    print(response.choices[0].message.content)

except Exception as e:
    print("API连接失败：")
    print(e)

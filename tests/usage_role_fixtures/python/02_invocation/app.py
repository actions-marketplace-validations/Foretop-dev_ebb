from langchain_openai import ChatOpenAI


def summarise(text: str) -> str:
    llm = ChatOpenAI(model="gpt-4o-mini")
    return llm.invoke(text)

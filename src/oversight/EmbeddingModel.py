from __future__ import annotations

from typing import Generator
import requests
import time
import os
from dotenv import load_dotenv
from math import floor
from .utils import chunked_iterable


class OpenRouterEmbeddings:
    """Embeddings via OpenRouter's OpenAI-compatible /embeddings endpoint.

    OpenRouter maps ``input_type`` onto Gemini's task type (search_document ->
    RETRIEVAL_DOCUMENT, search_query -> RETRIEVAL_QUERY). The stored corpus was
    embedded with those task types (langchain's GoogleGenerativeAIEmbeddings
    defaults), so they must be sent on every call or similarities drift.
    """

    url = "https://openrouter.ai/api/v1/embeddings"

    def __init__(self, model: str, api_key: str) -> None:
        self.model = model
        self.api_key = api_key

    def _embed(self, texts: list[str], input_type: str) -> list[list[float]]:
        response = requests.post(
            self.url,
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={"model": self.model, "input": texts, "input_type": input_type},
            timeout=60,
        )
        if not response.ok:
            raise RuntimeError(
                f"OpenRouter embedding failed ({response.status_code}): {response.text}"
            )
        data = response.json()["data"]
        return [d["embedding"] for d in sorted(data, key=lambda d: d["index"])]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embed(texts, "search_document")

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], "search_query")[0]


class EmbeddingModel:
    def __init__(self, model_name: str) -> None:
        load_dotenv()

        self.model_name = model_name
        self.words_per_token = 0.75  # TODO: Make this more accurate
        if model_name == "models/gemini-embedding-001":
            api_key = os.getenv("OPENROUTER_API_KEY")
            assert api_key is not None, (
                "OPENROUTER_API_KEY is not set in the .env file or environment variables"
            )
            self.model = OpenRouterEmbeddings("google/gemini-embedding-001", api_key)

            self.max_tokens = floor(2048 * 0.75)  # max abstract is 558 tokens
            self.max_requests_per_minute = floor(
                100_000 * 0.75
            )  # 75% of the max requests per minute
            # Takes around 25s to serve 1000 requests, so that's around 2000 rpm (way, way below the number that 100,000 threshold)
            # So don't worry about sleeping, just go 1000 at a time
            self.batch_size = 10

            self.inter_batch_sleep_time = 60
        else:
            raise ValueError(f"Model {model_name} not supported")

    def embed_documents_rate_limited(
        self, texts: list[str]
    ) -> Generator[list[float], None, None]:
        if len(texts) == 0:
            return

        assert self.model is not None, "You must load the model first"
        assert self.model_name == "models/gemini-embedding-001", (
            "Only gemini embeddings are supported for now"
        )

        # Truncate any text that would exceed the model's token budget.
        # Some scraped abstracts (notably PACMPL 'SCICO Journal-first' papers
        # whose abstract is the full paper-extension's body) blow past 1536
        # tokens. Rather than abort the whole batch, clip the long ones and
        # keep going — semantic retrieval on a head excerpt is still useful.
        max_words = int(self.max_tokens * self.words_per_token)
        truncated_texts: list[str] = []
        for text in texts:
            words = text.split()
            if len(words) > max_words:
                text = " ".join(words[:max_words])
            truncated_texts.append(text)
        texts = truncated_texts

        # loop through the texts in batches of max_texts_per_request
        for texts_chunk in chunked_iterable(texts, self.batch_size):
            human_readable_time = time.strftime("%H:%M:%S", time.localtime())
            print(f"Embedding {len(texts_chunk)} texts at {human_readable_time}.")
            time_start = time.time()

            new_embeddings: list[list[float]]
            for i in range(5):
                try:
                    new_embeddings = self.model.embed_documents(texts_chunk)
                    break
                except Exception as e:
                    print(f"Error embedding {len(texts_chunk)} texts: {e}")
                    for i, text in enumerate(texts_chunk):
                        print(f"text {i}: {text}")

                    print("Sleeping for 10 seconds")
                    time.sleep(10)
                    print(f"Retrying {i + 1} of 5")

            time_end = time.time()
            time_diff = time_end - time_start
            print(
                f"Done embedding {len(texts_chunk)} texts in {time_diff:.2f} seconds."
            )

            for embedding in new_embeddings:
                yield embedding


if __name__ == "__main__":
    chunked_list = [chunk for chunk in chunked_iterable(range(0, 100), 3)]

    print(chunked_list)

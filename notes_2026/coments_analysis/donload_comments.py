import os
from datetime import datetime
from typing import Iterable

from pydantic import BaseModel
import pandas as pd
from googleapiclient.discovery import build


class Comment(BaseModel):
    channelId: str
    videoId: str
    authorDisplayName: str
    textDisplay: str
    likeCount: int
    publishedAt: datetime
    updatedAt: datetime


class YoutubeClient:

    def __init__(self):
        API_KEY = os.getenv("YOUTUBE_API_KEY", "AhzaSvDH65N4hjdvz5smfgJag-4Hw0Cqhv4nzDOE")
        self.youtube = build("youtube", "v3", developerKey=API_KEY)

    def get_comments(self, video_id: str, limit = 100) -> Iterable[Comment]:
        next_page_token = None

        while True:
            request = self.youtube.commentThreads().list(
                part="snippet",
                videoId=video_id,
                maxResults=limit,
                pageToken=next_page_token,
                textFormat="plainText"
            )

            response = request.execute()
            for item in response["items"]:
                snippet = item["snippet"]["topLevelComment"]["snippet"]
                yield Comment.model_validate(snippet)

            next_page_token = response.get("nextPageToken")
            if not next_page_token:
                break


if __name__ == "__main__":

    video_id = "zZis75sAdPg"

    client = YoutubeClient()
    data = client.get_comments(video_id, limit=10)
    df = pd.DataFrame((d.model_dump(mode="json").values() for d in data),
                      columns=Comment.model_fields.keys())

    os.makedirs("comments", exist_ok=True)
    df.to_excel(f"comments/comments_{video_id}.xlsx", index=False)

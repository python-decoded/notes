import os
import sys
from datetime import datetime
from typing import Iterable

from pydantic import BaseModel
import pandas as pd
from googleapiclient.discovery import build


class Video(BaseModel):
    publishedAt: datetime
    title: str
    channelId: str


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
        API_KEY = os.environ["YOUTUBE_API_KEY"]
        self.youtube = build("youtube", "v3", developerKey=API_KEY)

    def get_video_info(self, video_id: str) -> Video:
        request = self.youtube.videos().list(part="snippet", id=video_id).execute()

        youtube_video = Video.model_validate(request["items"][0]["snippet"])

        return youtube_video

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
    client = YoutubeClient()
    os.makedirs("comments", exist_ok=True)
    video_id = sys.argv[1]

    video = client.get_video_info(video_id=video_id)
    print(video)
    with open(f"comments/videos.txt", "a", encoding="utf-8") as f:
        f.write(video.model_dump_json() + "\n")

    data = client.get_comments(video_id, limit=2000)
    df = pd.DataFrame((d.model_dump(mode="json").values() for d in data),
                      columns=Comment.model_fields.keys())

    df = df.replace(r"\x00", "", regex=True)
    df.to_excel(f"comments/comments_{video_id}.xlsx", index=False)
    print(f"Вивантажено {len(df)} коментарів")

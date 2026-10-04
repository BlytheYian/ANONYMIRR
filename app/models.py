import enum
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Platform(enum.Enum):
    youtube = "youtube"
    bilibili = "bilibili"
    twitch = "twitch"
    tiktok = "tiktok"


class ItemType(enum.Enum):
    video = "video"
    live = "live"


class SourceType(enum.Enum):
    account = "account"
    watch_target = "watch_target"


class StatSource(enum.Enum):
    scheduled = "scheduled"
    on_visit = "on_visit"


class Group(Base):
    __tablename__ = "group"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50), index=True)
    pic: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    creators: Mapped[list["Creator"]] = relationship(back_populates="group")


class Creator(Base):
    __tablename__ = "creator"

    id: Mapped[int] = mapped_column(primary_key=True)
    display_name: Mapped[str] = mapped_column(String(100), index=True)
    group_id: Mapped[int | None] = mapped_column(ForeignKey("group.id", ondelete="SET NULL"), index=True)
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    banner_url: Mapped[str | None] = mapped_column(String(500))
    bio: Mapped[str | None] = mapped_column(Text)
    last_content_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    group: Mapped["Group | None"] = relationship(back_populates="creators")
    watch_targets: Mapped[list["WatchTarget"]] = relationship(
        back_populates="creator", cascade="all, delete-orphan", order_by="WatchTarget.position"
    )


class WatchTarget(Base):
    __tablename__ = "watch_target"
    __table_args__ = (UniqueConstraint("platform", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    creator_id: Mapped[int] = mapped_column(ForeignKey("creator.id", ondelete="CASCADE"), index=True)
    platform: Mapped[Platform] = mapped_column(Enum(Platform, native_enum=False))
    external_id: Mapped[str] = mapped_column(String(100))
    channel_url: Mapped[str] = mapped_column(String(500))
    account_name: Mapped[str | None] = mapped_column(String(100))
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    follower_count: Mapped[int | None] = mapped_column()
    is_live: Mapped[bool] = mapped_column(default=False, index=True)
    live_title: Mapped[str | None] = mapped_column(String(200))
    live_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    auto_download: Mapped[bool] = mapped_column(default=False)
    auto_record: Mapped[bool] = mapped_column(default=False)
    added_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    position: Mapped[int] = mapped_column(default=0)
    content_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    history_sync_cursor: Mapped[str | None] = mapped_column(Text)
    live_thumbnail_url: Mapped[str | None] = mapped_column(String(500))
    live_room_id: Mapped[int | None] = mapped_column()
    live_video_id: Mapped[str | None] = mapped_column(String(50))

    creator: Mapped["Creator"] = relationship(back_populates="watch_targets")
    content_items: Mapped[list["ContentItem"]] = relationship(
        back_populates="watch_target", cascade="all, delete-orphan"
    )


class ContentItem(Base):
    __tablename__ = "content_item"
    __table_args__ = (UniqueConstraint("watch_target_id", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_type: Mapped[SourceType] = mapped_column(
        Enum(SourceType, native_enum=False), default=SourceType.watch_target
    )
    watch_target_id: Mapped[int | None] = mapped_column(
        ForeignKey("watch_target.id", ondelete="CASCADE"), index=True
    )
    account_id: Mapped[int | None] = mapped_column()
    item_type: Mapped[ItemType] = mapped_column(Enum(ItemType, native_enum=False))
    external_id: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(300))
    thumbnail_url: Mapped[str | None] = mapped_column(String(500))
    published_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    is_live: Mapped[bool] = mapped_column(default=False)
    comments_synced_at: Mapped[datetime | None] = mapped_column(DateTime)

    watch_target: Mapped["WatchTarget | None"] = relationship(back_populates="content_items")
    comments: Mapped[list["Comment"]] = relationship(
        back_populates="content_item", cascade="all, delete-orphan"
    )
    collaborators: Mapped[list["ContentItemCollaborator"]] = relationship(
        back_populates="content_item", cascade="all, delete-orphan"
    )
    stats: Mapped[list["ContentItemStat"]] = relationship(
        back_populates="content_item", cascade="all, delete-orphan"
    )


class ContentItemCollaborator(Base):
    __tablename__ = "content_item_collaborator"

    id: Mapped[int] = mapped_column(primary_key=True)
    content_item_id: Mapped[int] = mapped_column(ForeignKey("content_item.id", ondelete="CASCADE"), index=True)
    platform: Mapped[Platform] = mapped_column(Enum(Platform, native_enum=False))
    platform_uid: Mapped[str] = mapped_column(String(100))
    is_primary: Mapped[bool] = mapped_column(default=False)
    role: Mapped[str | None] = mapped_column(String(100))

    content_item: Mapped["ContentItem"] = relationship(back_populates="collaborators")


class ContentItemStat(Base):
    __tablename__ = "content_item_stat"
    __table_args__ = (Index("ix_content_item_stat_item_recorded", "content_item_id", "recorded_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    content_item_id: Mapped[int] = mapped_column(ForeignKey("content_item.id", ondelete="CASCADE"), index=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    view_count: Mapped[int | None] = mapped_column()
    like_count: Mapped[int | None] = mapped_column()
    comment_count: Mapped[int | None] = mapped_column()
    source: Mapped[StatSource] = mapped_column(Enum(StatSource, native_enum=False))

    content_item: Mapped["ContentItem"] = relationship(back_populates="stats")


class Comment(Base):
    __tablename__ = "comment"

    id: Mapped[int] = mapped_column(primary_key=True)
    content_item_id: Mapped[int] = mapped_column(ForeignKey("content_item.id", ondelete="CASCADE"), index=True)
    author_name: Mapped[str] = mapped_column(String(100))
    author_external_id: Mapped[str | None] = mapped_column(String(100))
    author_avatar_url: Mapped[str | None] = mapped_column(String(500))
    content: Mapped[str] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(DateTime)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    parent_comment_id: Mapped[int | None] = mapped_column(ForeignKey("comment.id", ondelete="CASCADE"))
    reply_to_author_name: Mapped[str | None] = mapped_column(String(100))

    content_item: Mapped["ContentItem"] = relationship(back_populates="comments")


class FavoriteFolder(Base):
    __tablename__ = "favorite_folder"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    favorites: Mapped[list["Favorite"]] = relationship(back_populates="folder", cascade="all, delete-orphan")


class Favorite(Base):
    __tablename__ = "favorite"
    __table_args__ = (UniqueConstraint("folder_id", "content_item_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    folder_id: Mapped[int] = mapped_column(ForeignKey("favorite_folder.id", ondelete="CASCADE"), index=True)
    content_item_id: Mapped[int] = mapped_column(ForeignKey("content_item.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    folder: Mapped["FavoriteFolder"] = relationship(back_populates="favorites")

import os

from celery import Celery

celery_app = Celery(
    "creator_review", # 应用名
    broker=os.environ["CELERY_BROKER_URL"],
    include=["worker.tasks"],
)

celery_app.conf.update(
    task_serializer="json", # 任务消息用json，拒绝pickle反序列攻击
    accept_content=["json"], # 只接受json
    task_ignore_result=True, # 不存储任务结果到backend

    # celery默认会在消息发布失败自动重试，这里关闭，失败后由outbox保留记录，后续重新投递
    task_publish_retry=False,

    # 设置短超时，连接 broker超时3秒，socket连接/读写超时3秒，快速失败进入下轮重试，不长期挂起
    broker_connection_timeout=3,
    broker_transport_options={
        "socket_connect_timeout": 3,
        "socket_timeout": 3,
    },
)
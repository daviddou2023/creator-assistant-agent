from app.task_store import MemoryTaskStore

# 下划线表示模块私有，外部不直接import，而是通过下面函数获取
_task_store = MemoryTaskStore()

def get_task_store() -> MemoryTaskStore:
    return _task_store # 直接返回全局实例
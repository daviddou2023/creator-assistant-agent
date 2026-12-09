from getpass import getpass # 标准库：输入时不回显

from app.database import SessionLocal
from app.models import User
from app.security import hash_password


def main() -> None:
    username = input("用户名：").strip()
    password = getpass("密码：")

    if not username or not password:
        raise ValueError("用户名和密码不能为空")

    with SessionLocal() as db:
        user = User(
            username=username,
            password_hash=hash_password(password), # 存哈希，不存明文
        )
        db.add(user) # 加入会话
        db.commit() # 落库
        print(f"用户创建成功：{user.id}")


if __name__ == "__main__":
    main()
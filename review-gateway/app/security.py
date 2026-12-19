import os
from datetime import datetime, timedelta, timezone
from uuid import UUID

import jwt
from pwdlib import PasswordHash


JWT_SECRET = os.environ["JWT_SECRET"]
JWT_ALGORITHM = "HS256"
JWT_ISSUER = "review-gateway" # 声明谁签发的
JWT_AUDIENCE = "review-gateway-api" # 声明给谁用的

password_hasher = PasswordHash.recommended() # 用专用哈希密码自动生成随机盐编码进入结果字符串。


# 注册时调用，把明文密码的哈希串进行存储
def hash_password(password: str) -> str:
    return password_hasher.hash(password)

# 登录时调用，用用户输入的明文和库里存的哈希进行校验
def verify_password(password: str, password_hash: str) -> bool:
    return password_hasher.verify(password, password_hash) # verify内部会从哈希串里解析出盐和参数，用同样算法重算并恒定时间比较，防止时序攻击


# 签发访问令牌
def create_access_token(user_id: UUID) -> str:
    now = datetime.now(timezone.utc)

    payload = {
        "sub": str(user_id), # 用户ID，JWT规范要求是字符串
        "iat": now, # issued at：签发时间
        "exp": now + timedelta(minutes=600), # expiration：过期时间，这里是为了方便测试时候不过期
        "iss": JWT_ISSUER, # 签发者
        "aud": JWT_AUDIENCE, # 受众
        "token_type": "access", # 自定义声明
    }
    # 生成三段式 JWT
    return jwt.encode(
        payload,
        JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )

# 解析令牌
def decode_access_token(token: str) -> UUID:
    payload = jwt.decode(
        token,
        JWT_SECRET,
        algorithms=[JWT_ALGORITHM], # 校验算法由服务端固定，Token里有声明别的算法直接拒绝
        issuer=JWT_ISSUER, # 校验iss
        audience=JWT_AUDIENCE, # 校验aud
        options={
            "require": [ # 必含的声明
                "sub", "iat", "exp", "iss", "aud", "token_type"
            ]
        },
    )


    # 明确只接受 access token
    if payload["token_type"] != "access":
        raise jwt.InvalidTokenError("Unexpected token type")

    return UUID(payload["sub"])
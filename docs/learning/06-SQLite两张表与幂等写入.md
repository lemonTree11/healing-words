# 06 SQLite 两张表与幂等写入

这一篇讲数据库部分。表只有两张，字段不到十个，但有几个决定是**必须想清楚**的。

## 一、表结构

```sql
CREATE TABLE IF NOT EXISTS users(
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    code       TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS moods(
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day        TEXT NOT NULL,
    tone       TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, day)
);
```

七行 SQL，但包含四个设计决定。

## 二、决定一：为什么拆两张表

想一下如果把码直接存在 `moods` 里会怎样：

```
moods(code, day, tone)
ABCD-EFGH | 2026-12-16 | tired
ABCD-EFGH | 2026-12-17 | wronged
ABCD-EFGH | 2026-12-18 | praise
```

看起来也能用。但有两个问题：

**问题一：信息冗余。** 同一个码重复了 30 次（30 天的记录）。如果哪天要加一个"创建时间"，就要在 30 行里都写一遍。

**问题二：写入时可能分裂。** 如果哪天允许"换码"，在单表结构下要把 30 行全部更新。中途失败就会出现"一半旧码、一半新码"的状态。

拆成两张表之后：码属于"人"，心情属于"记录"，一个码对应多条记录。改码只改一行。

这就是**第一范式**的实际意义：不要把"实体的属性"和"关系的属性"混在一张表里。听起来抽象，但落到"码重复 30 次"就很具体了。

## 三、决定二：为什么主键是 `(user_id, day)`

这是整个设计里最关键的一行：

```sql
PRIMARY KEY (user_id, day)
```

复合主键，意思是"同一个人 + 同一天"这个组合唯一。

### 它保证了什么

页面上的心情页是 **7×4 = 28 个格子**，一天一格。如果同一天允许有两条记录：

- 格子会画出两个点，或者叠在一起
- 统计"最近四周来过 15 次"会算错
- 合并时 `local[k]` 和 `remote[k]` 会各取到一条，另一条静默丢失

有了这个主键，**数据库层面就保证了"一天只有一条"**。应用层不需要写 `if exists then update else insert` 的判断，也不可能因为并发而插出两条。

### 这比"应用层判断"强在哪

如果靠应用层：

```python
row = c.execute("SELECT ... WHERE user_id=? AND day=?").fetchone()
if row:
    c.execute("UPDATE ...")
else:
    c.execute("INSERT ...")
```

两个问题：

1. **两次往返**，慢一点（这里不致命）
2. **有竞态窗口**。两个请求同时查，都没查到，然后都插入——如果没主键约束，就会出现两条。

主键约束是把"不变量"交给数据库守。**数据库是唯一能真正保证"唯一"的地方**，应用层只能"尽量减少概率"。

## 四、决定三：`ON CONFLICT ... DO UPDATE` 是 upsert

```python
c.execute("""
    INSERT INTO moods(user_id, day, tone, updated_at)
    VALUES(?, ?, ?, ?)
    ON CONFLICT(user_id, day) DO UPDATE SET
        tone = excluded.tone,
        updated_at = excluded.updated_at
""", (uid, body.day, body.tone, ts))
```

一条 SQL 完成"有就改，没有就插"。

`excluded` 是 SQLite 的关键字，指"这次本来要插入的那一行"。所以 `tone = excluded.tone` 意思是"用新值覆盖旧值"。

这个语法从 SQLite 3.24（2018）开始支持。更老的写法是 `INSERT OR REPLACE`，但那个会**先删后插**——如果有外键指向这一行，级联删除会被触发，很危险。**`ON CONFLICT DO UPDATE` 是"改"，`INSERT OR REPLACE` 是"删了重建"，两者不一样。**

### 幂等性

这个 upsert 让 PUT 变成了真正幂等的：

```python
# 发三次，结果一样
for _ in range(3):
    client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "tired"})
```

测试里 `test_write_is_idempotent` 就是验证这个。它守的不只是"功能对不对"，是"网络重试安全不安全"。

## 五、决定四：为什么时间用 TEXT 不用 TIMESTAMP

```python
c.execute("INSERT INTO users(code, created_at) VALUES(?, ?)", (code, now_iso()))
```

`now_iso()` 返回的是字符串：`2026-12-18T13:20:00+00:00`。

SQLite 其实没有真正的日期类型，`TIMESTAMP` 也只是 TEXT 的别名。用 TEXT 存 ISO 8601 有三个好处：

1. **可读**。打开数据库文件，`sqlite3 heal.db "select * from moods"` 能直接看懂。
2. **可排序**。ISO 格式的字符串，字典序 = 时间序。`ORDER BY day` 不用任何转换。
3. **跨语言一致**。Python、JS、Go 都能直接解析这个格式。

反面：不能直接做"日期加减"。比如"查最近 7 天"要写成：

```sql
WHERE day >= date('now', '-7 days')
```

但这里根本不需要这种查询（前端自己算 28 格），所以这个缺点不影响。

> **不要为了"理论上更正确"去用 SQLite 的 datetime 函数。** 它有一堆坑（时区、格式、`localtime` 修饰符的行为），而字符串比较在这里完全够。

## 六、`contextmanager` 让事务不会漏

```python
@contextmanager
def db():
    conn = sqlite3.connect(db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
```

用起来是：

```python
with db() as c:
    c.execute("DELETE FROM moods WHERE user_id = ?", (uid,))
```

### 为什么 `commit` 放在 `yield` 之后

只有**正常走完** `with` 块才会执行 `conn.commit()`。如果中途抛异常，会跳到 `finally`，`commit` 被跳过——而 SQLite 里不 commit 就等于回滚。

这是"默认安全"的写法：忘记 commit 不会丢数据（会自动提交），出错了不会留半截（自动回滚）。

### 为什么 `finally` 里必须 `close`

SQLite 的连接不关，会一直持有文件锁。长时间运行的服务如果不关连接，最后会变成"所有写入都超时"——而且报的错是 `database is locked`，和"没关连接"之间看不出关系。

Python 的 GC 理论上会回收，但**不能靠 GC 关资源**。文件句柄、网络连接、数据库连接都属于"必须显式释放"的东西。

### `row_factory = sqlite3.Row`

```python
conn.row_factory = sqlite3.Row
# 之后：
row["day"]        # 按列名取值
```

默认返回的是元组，只能 `row[0]`。按列名取值的好处是：**加一列、调顺序都不会让代码错位**。

`SELECT day, tone, updated_at` 如果哪天改成 `SELECT updated_at, day, tone`，用 `row[0]` 的地方全部错位，而且不报错（都是字符串，能存能取，只是值错了）。用 `row["day"]` 就完全不受影响。

这种"不报错但结果错"的 bug 最耗时间，值得多写几个字避开。

### `PRAGMA journal_mode=WAL`

WAL = Write-Ahead Logging。默认模式下，读会阻塞写、写会阻塞读。WAL 模式下读和写可以并发。

对这个项目（偶尔写、经常读）明显更顺。代价是数据库目录会多出 `-wal` 和 `-shm` 两个文件——备份的时候要一起拷，或者先 `VACUUM`。

### `PRAGMA foreign_keys=ON`

**SQLite 的外键约束默认是关闭的。** 这一行不开，`ON DELETE CASCADE` 就完全不生效——删一个用户，他的记录全部变成孤儿。

而且这个 PRAGMA 是**每个连接**都要设的，不是全局的。所以它必须在 `db()` 里、每次建连接时都执行一遍。

> 这是 SQLite 最反直觉的一个设计。很多"我的级联删除没生效"的问题，都是因为漏了这一行。

## 七、参数化查询：`?` 不是可选的

```python
c.execute("SELECT id FROM users WHERE code = ?", (code,))
```

**绝不能**写成：

```python
c.execute(f"SELECT id FROM users WHERE code = '{code}'")   # ← 灾难
```

后者就是 SQL 注入。虽然这里的 `code` 来自 URL，看起来"只有字母数字"，但：

- 路由参数可以是任意字符串（`/api/moods/'; DROP TABLE moods; --`）
- Pydantic 只校验了 `day` 和 `tone`，**没有校验路径里的 `code`**

参数化查询让数据库自己处理转义，从根上消除注入。这条没有例外，没有"这里安全所以不用"。

## 八、`user_id_of`：把重复的三行收成一处

```python
def user_id_of(c: sqlite3.Connection, code: str) -> int:
    row = c.execute("SELECT id FROM users WHERE code = ?", (code,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="code not found")
    return row["id"]
```

四个接口（GET/PUT/DELETE moods）都要先"查码 → 拿 id"，所以抽出来。

好处不只是少写几行：

- 404 的判断只有一处，不会出现"某个接口忘了判"
- 以后要加"码过期"之类的逻辑，只改这里
- 测试 `test_unknown_code_404` 一次覆盖三个接口，正是因为它走的是同一个函数

## 九、为什么用 `sqlite3` 标准库而不是 ORM

```python
import sqlite3
```

不用 SQLAlchemy 的理由，代码注释里写了：

> 这张表一共两个、字段加起来不到十个，用 ORM 是给自己加一层要学的东西。标准库的 sqlite3 自带在 Python 里，装都不用装。

具体算一下收益：

| | 标准库 sqlite3 | SQLAlchemy |
|---|---|---|
| 依赖 | 0（自带） | 1 个包 + 可能的驱动 |
| 学习成本 | 会 SQL 就行 | 模型定义、Session、关系、迁移 |
| 这次要写的 SQL | 约 8 句 | 约 8 句（但要用 ORM 语法表达） |
| 换数据库时 | 重写这 8 句 | 改一行连接串 |
| 复杂查询 | 写 SQL | 写 SQL 或者用 ORM 拼（经常更麻烦） |

在"只有 8 句 SQL、不打算换库"的前提下，ORM 的收益是负的。

**但要注意前提**：如果表有 15 个、有关联查询、有迁移需求，ORM 就划算了。**不要把这个结论当成"永远不用 ORM"。**

## 十、没有日志表，是设计

这个后端不记录：IP、设备、访问时间、请求路径。

一般的 Web 服务会默认记这些（访问日志），但这里没有。

理由：

> 不记录 IP、不记录设备、不记录访问日志。少存一样东西，就少一份要保护、要解释、要删掉的责任。

这是一个**产品决定**，不是技术限制。一个"记录你今天心情不好"的服务，如果还存着用户的 IP 和设备指纹，那这些数据的存在就需要解释——尤其在国内的合规环境下。

代价是：出问题没法排查（"昨天有没有人报错？"不知道）。这个项目接受这个代价，因为用户量小、故障影响小。

## 可以自己动手验证的地方

1. **看表结构**：

```powershell
.\server\.venv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect('server/heal.db'); print(c.execute('select sql from sqlite_master').fetchall())"
```

2. **验证外键开关的必要性**：在 `db()` 里临时注释掉 `PRAGMA foreign_keys=ON`，然后删一个 user，看 moods 里的记录还在不在。

3. **验证 upsert**：连续 PUT 同一天三次，然后 `SELECT count(*) FROM moods`——应该是 1。

4. **验证 WAL**：跑起来之后 `ls server/`，会看到 `heal.db`、`heal.db-wal`、`heal.db-shm` 三个文件。

## 一句话总结

这七行 SQL 里最重要的不是字段，是**主键选了 `(user_id, day)`**。它把"一天只能有一条"这个业务规则，变成了数据库层面不可违反的约束——应用层再怎么并发、再怎么重试，都插不出第二条。这是"用约束代替判断"的典型：**能交给数据库保证的事，别在代码里祈祷。**
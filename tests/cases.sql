-- One statement per line. SQLite's answer is the expected answer; an error must also be an error.
CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, city TEXT)
CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL, note TEXT)
CREATE TABLE users (id INTEGER PRIMARY KEY)
INSERT INTO users VALUES (1, 'Ada', 'York'), (2, 'Bob', NULL), (3, 'Zoë', 'Leeds'), (4, 'O''Neil', 'York')
INSERT INTO orders VALUES (1, 1, 10.5, 'a'), (2, 1, 0.25, NULL), (3, 3, -4.0, 'tab'), (4, 9, 100.0, '50% off'), (5, NULL, NULL, '')
INSERT INTO orders (id, amount) VALUES (6, 7.75)
INSERT INTO users VALUES (1, 'Clash', 'Bath')
SELECT * FROM users ORDER BY id
INSERT INTO users VALUES (10, 'New', 'Ely'), (2, 'Clash', 'Ely')
SELECT COUNT(*) FROM users
INSERT INTO users VALUES (5)
SELECT * FROM nowhere
SELECT nothing FROM users
SELEC * FROM users
SELECT name FROM users WHERE city = 'York' ORDER BY name DESC
SELECT name FROM users WHERE city <> 'York' ORDER BY id
SELECT name FROM users WHERE city IS NULL
SELECT name FROM users WHERE city = NULL
SELECT id FROM orders WHERE note LIKE '%off' ORDER BY id
SELECT id FROM orders WHERE note LIKE 'T_B' ORDER BY id
SELECT id, amount * 2 + 1 FROM orders ORDER BY id
SELECT id FROM orders WHERE amount > 0 AND (note IS NULL OR id = 1) ORDER BY id
SELECT id, amount FROM orders ORDER BY amount, id
SELECT id, amount FROM orders ORDER BY amount DESC, id LIMIT 2
SELECT COUNT(*), COUNT(amount), SUM(amount), AVG(amount), MIN(amount), MAX(amount) FROM orders
SELECT COUNT(*), SUM(amount), MIN(note) FROM orders WHERE id > 1000
SELECT user_id, COUNT(*), SUM(amount) FROM orders GROUP BY user_id ORDER BY user_id
SELECT user_id, COUNT(*) FROM orders WHERE id > 1000 GROUP BY user_id
SELECT orders.id, users.name FROM orders JOIN users ON orders.user_id = users.id ORDER BY orders.id
SELECT users.city, SUM(orders.amount) FROM orders JOIN users ON orders.user_id = users.id GROUP BY users.city ORDER BY users.city
CREATE INDEX orders_user ON orders (user_id)
CREATE INDEX orders_user ON orders (user_id)
SELECT id FROM orders WHERE user_id = 1 ORDER BY id
UPDATE orders SET user_id = 3 WHERE id = 1
SELECT id FROM orders WHERE user_id = 1 ORDER BY id
SELECT id FROM orders WHERE user_id = 3 ORDER BY id
BEGIN
DELETE FROM orders WHERE user_id = 3
UPDATE users SET name = 'gone'
INSERT INTO users VALUES (50, 'temp', 'temp')
SELECT COUNT(*) FROM orders
ROLLBACK
SELECT id FROM orders WHERE user_id = 3 ORDER BY id
SELECT * FROM users ORDER BY id
BEGIN
BEGIN
COMMIT
COMMIT
ROLLBACK
UPDATE orders SET note = 'x', amount = amount + 1 WHERE id = 3
DELETE FROM orders WHERE id = 4
DELETE FROM orders WHERE id = 4
SELECT * FROM orders ORDER BY id
UPDATE users SET id = 2 WHERE id = 1
SELECT id FROM users ORDER BY id
INSERT INTO users VALUES (9223372036854775807, 'big', 'x')
SELECT id FROM users WHERE id = 9223372036854775807

from starlette.applications import Starlette
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse
from starlette.routing import Route, Mount
from starlette.templating import Jinja2Templates
from starlette.staticfiles import StaticFiles
import config
import mysql.connector
from mysql.connector import errorcode
from argon2 import PasswordHasher
from uuid import uuid4
from time import time
import json

ph = PasswordHasher()
templates = Jinja2Templates(directory='templates')

debug = config.debug_mode

try:
    cnx = mysql.connector.connect(
        user       = config.mysql_user,
        password   = config.mysql_pass,
        host       = config.mysql_host,
        database   = config.mysql_db,
        autocommit = True,
        buffered=True)
except mysql.connector.Error as err:
    if err.errno == errorcode.ER_ACCESS_DENIED_ERROR:
        raise Exception('Something is wrong with your username or password.')
    elif err.errno == errorcode.ER_BAD_DB_ERROR:
        raise Exception('Database does not exist.')
    else:
        raise Exception(err)
else:
    SQL = cnx.cursor()

if not SQL: raise Exception('Could not connect to SQL.')

async def check_shadowbanned(user_id):
    SQL.execute("SELECT shadowban FROM eventpanel_users WHERE id = %s", [user_id])
    result = SQL.fetchone()[0]
    if result:
        return bool(result)
    return False

async def check_admin(user_id):
    SQL.execute("SELECT admin FROM eventpanel_users WHERE id = %s", [user_id])
    result = SQL.fetchone()[0]
    if result:
        return bool(result)
    return False

async def get_linked_roblox(user_id):
    SQL.execute("SELECT linked_roblox_id, linked_roblox_name, linked_roblox_display_name FROM eventpanel_users WHERE id = %s", [user_id])
    data = SQL.fetchone()
    if data and data[0] != "none":
        data_to_return = {"id": data[0], "name": data[1], "display_name": data[2]}
        return data_to_return

    return False

async def get_session(request):
    # Get the cookie from the request
    cookie = request.cookies.get("token")
    if cookie:
        # Get the token from the db
        SQL.execute("SELECT user_id, expire_time FROM eventpanel_sessions WHERE token = %s", [cookie])
        data = SQL.fetchone()
        # check we got a token, and it's not expired
        if data and data[1] > time():
            return data[0]
    
    # we either didn't get a valid cookie, or it's expired
    return False

async def link_page(user_id, request):
    SQL.execute("SELECT link_code_roblox FROM eventpanel_users WHERE id = %s", [user_id])
    link_code = SQL.fetchone()[0]

    if link_code == "none":
        link_code = uuid4().hex
        SQL.execute("UPDATE eventpanel_users SET link_code_roblox = %s WHERE id = %s", [link_code, user_id])

    return templates.TemplateResponse(request, 'link_accounts.html', {'code_roblox': f':link_account {link_code}'})

async def link_roblox_account(request):
    try:
        # validate the API key
        if request.query_params.get("key") != config.api_key:
            return PlainTextResponse("error: key")

        # validate the code
        code = request.query_params.get("code")
        
        if len(code) != 32:
            print(f"got invalid code: {code}")
            return PlainTextResponse("error: code")

        SQL.execute("SELECT id FROM eventpanel_users WHERE link_code_roblox = %s", [code])
        user_id = SQL.fetchone()[0]
        if not user_id:
            return PlainTextResponse("error: code")

        username = request.query_params.get("username")
        display_name = request.query_params.get("display_name")
        roblox_id = request.query_params.get("user_id")

        SQL.execute("UPDATE eventpanel_users SET linked_roblox_id = %s, linked_roblox_name = %s, linked_roblox_display_name = %s, link_code_roblox = 'none' WHERE id = %s", [roblox_id, username, display_name, user_id])
        return PlainTextResponse("ok")
    except Exception as e:
        print(e)
        return PlainTextResponse("error: exception")

async def check_shifts(request):
    try:
        #validate the API key
        if request.query_params.get("key") != config.api_key:
            return PlainTextResponse("error: key")
        
        current_time = time()
        time_margin = 60*61 # 61 minutes
        SQL.execute("SELECT eventpanel_users.linked_roblox_id FROM eventpanel_shift_signups JOIN eventpanel_shifts ON eventpanel_shift_signups.shift_id = eventpanel_shifts.id JOIN eventpanel_users ON eventpanel_users.id = eventpanel_shift_signups.user_id WHERE eventpanel_shifts.end_time > %s AND %s > eventpanel_shifts.start_time AND eventpanel_users.shadowban != 1",[current_time - time_margin, current_time + time_margin])
        return PlainTextResponse(json.dumps(list(set(SQL.fetchall()))))
    except Exception as e:
        print(e)
        return PlainTextResponse("error: exception")

async def check_allowed(request):
    try:
        #validate the API key
        if request.query_params.get("key") != config.api_key:
            return PlainTextResponse("error: key")
        
        SQL.execute("SELECT linked_roblox_id FROM eventpanel_users WHERE linked_roblox_id != 'none' AND eventpanel_users.shadowban != 1")
        return PlainTextResponse(json.dumps(SQL.fetchall()))
    except Exception as e:
        print(e)
        return PlainTextResponse("error: exception")

async def panel(request):
    user_id = await get_session(request)

    if not user_id: 
        return RedirectResponse("/login", status_code=303)

    linked_roblox = await get_linked_roblox(user_id)
    if not linked_roblox:
        return await link_page(user_id, request)


    SQL.execute("SELECT long_name, short_name, show_short_name, id FROM eventpanel_roles")
    roles = SQL.fetchall()
    SQL.execute("SELECT id, start_time, end_time FROM eventpanel_shifts")
    shift_times = SQL.fetchall()
    return templates.TemplateResponse(request, 'panel_shifts.html', {'roles': roles, 'shift_times': json.dumps(shift_times), 'shifts': shift_times})

async def shift_signup(request):
    try:
        user_id = await get_session(request)

        if not user_id: 
            return RedirectResponse("/login", status_code=303)

        linked_roblox = await get_linked_roblox(user_id)
        if not linked_roblox:
            return await link_page(user_id, request)

        shift_id = request.query_params.get("shift_id")
        role_id = request.query_params.get("role_id")

        shadowbanned = await check_shadowbanned(user_id)
        if shadowbanned:
            SQL.execute("SELECT eventpanel_shift_signups.user_id FROM eventpanel_shift_signups LEFT JOIN eventpanel_users ON eventpanel_shift_signups.user_id = eventpanel_users.id WHERE eventpanel_shift_signups.shift_id = %s AND eventpanel_shift_signups.role_id = %s", [shift_id, role_id])
        else:
            SQL.execute("SELECT eventpanel_shift_signups.user_id FROM eventpanel_shift_signups LEFT JOIN eventpanel_users ON eventpanel_shift_signups.user_id = eventpanel_users.id WHERE eventpanel_shift_signups.shift_id = %s AND eventpanel_shift_signups.role_id = %s AND eventpanel_users.shadowban != 1", [shift_id, role_id])
        data = SQL.fetchone()
        # there is already a shift here
        if data:
            if data[0] == user_id:
                # it's our shift, let's remove ourselves from it
                SQL.execute("DELETE FROM eventpanel_shift_signups WHERE user_id = %s AND shift_id = %s and role_id = %s", [user_id, shift_id, role_id])
                return PlainTextResponse("ok")
            else:
                # not our shift
                return PlainTextResponse("error: taken")
        
        SQL.execute("SELECT user_id FROM eventpanel_shift_signups WHERE shift_id = %s AND user_id = %s", [shift_id, user_id])
        data = SQL.fetchone()
        if data:
            SQL.execute("DELETE FROM eventpanel_shift_signups WHERE user_id = %s AND shift_id = %s", [user_id, shift_id])


        SQL.execute("INSERT INTO eventpanel_shift_signups (id, user_id, shift_id, role_id) VALUES (NULL, %s, %s, %s)", [user_id, shift_id, role_id])
        return PlainTextResponse("ok")
    except Exception as e:
        print(e)
        return PlainTextResponse("error: exception")

async def get_shift_users(request):
    user_id = await get_session(request)

    if not user_id: 
        return RedirectResponse("/login", status_code=303)

    shadowbanned = await check_shadowbanned(user_id)

    linked_roblox = await get_linked_roblox(user_id)
    if not linked_roblox:
        return await link_page(user_id, request)

    shift_id = request.query_params.get("shift_id")
    if shift_id == "all":
        if shadowbanned:
            SQL.execute("SELECT eventpanel_shift_signups.role_id, eventpanel_users.username, eventpanel_users.linked_roblox_name, eventpanel_shift_signups.shift_id FROM eventpanel_shift_signups LEFT JOIN eventpanel_users ON eventpanel_shift_signups.user_id = eventpanel_users.id",)
        else:
            SQL.execute("SELECT eventpanel_shift_signups.role_id, eventpanel_users.username, eventpanel_users.linked_roblox_name, eventpanel_shift_signups.shift_id FROM eventpanel_shift_signups LEFT JOIN eventpanel_users ON eventpanel_shift_signups.user_id = eventpanel_users.id WHERE eventpanel_users.shadowban != 1",)
        return PlainTextResponse(json.dumps(SQL.fetchall()))
    if shadowbanned:
        SQL.execute("SELECT eventpanel_shift_signups.role_id, eventpanel_users.username, eventpanel_users.linked_roblox_name FROM eventpanel_shift_signups LEFT JOIN eventpanel_users ON eventpanel_shift_signups.user_id = eventpanel_users.id WHERE eventpanel_shift_signups.shift_id = %s", [shift_id])
    else:
        SQL.execute("SELECT eventpanel_shift_signups.role_id, eventpanel_users.username, eventpanel_users.linked_roblox_name FROM eventpanel_shift_signups LEFT JOIN eventpanel_users ON eventpanel_shift_signups.user_id = eventpanel_users.id WHERE eventpanel_shift_signups.shift_id = %s AND eventpanel_users.shadowban != 1", [shift_id])
    return PlainTextResponse(json.dumps(SQL.fetchall()))



async def homepage(request):
    user_id = await get_session(request)
    if user_id:
        return RedirectResponse("/panel", status_code=303)
    else:
        return RedirectResponse("/login", status_code=303)

class RegistrationFailedException(Exception):
    pass

async def create_token(user_id, expire_time):
    token = str(uuid4())
    current_time = time()
    SQL.execute("INSERT INTO eventpanel_sessions (id, user_id, token, expire_time) VALUES (NULL, %s, %s, %s)", [user_id, token, current_time + expire_time])
    return token

async def register(request):
    try:
        params = await request.form()
        username = params.get("username")

        if len(username) > 20:
            raise RegistrationFailedException("That username is too long! (limit is 20)")

        if len(username) < 2:
            raise RegistrationFailedException("That username is too short!")

        # Check if account already exists
        SQL.execute("SELECT count(id) FROM eventpanel_users WHERE username = %s", [username])
        if SQL.fetchone()[0]:
            raise RegistrationFailedException("An account with that username already exists!")

        if len(params.get("password")) < 8:
            raise RegistrationFailedException("That password is too short!")

        # get the password and hash it
        password = ph.hash(params.get("password"))

        ipbanned = False
        ip_addr = request.client.host

        SQL.execute("SELECT id FROM eventpanel_banned_ips WHERE ip = %s", [ip_addr])
        result = SQL.fetchone()
        if result:
            if result[0]:
                ipbanned = True

        # create the account
        SQL.execute("INSERT INTO eventpanel_users (id, username, password, shadowban, ip) VALUES (NULL, %s, %s, %s, %s);", [username, password, int(ipbanned), ip_addr])

        # get the user id of the account we just made
        SQL.execute("SELECT id FROM eventpanel_users WHERE username = %s", [username])
        user_id = SQL.fetchone()[0]

        # Reponse code 303 because we want the browser to send a GET, not POST
        response = RedirectResponse("/", status_code=303)

        # Generate a token to authenticate the user (token expires after 18000 seconds)
        token = await create_token(user_id, 18000) 
        response.set_cookie("token", token, expires=18000, samesite="strict", secure=not debug)

        # Send it all to the browser
        return response

    except RegistrationFailedException as e:
        return templates.TemplateResponse(request, 'register.html', {'warn': e})
    
    except Exception as e:
        print(e)
        return templates.TemplateResponse(request, 'register.html', {'warn': 'An error occurred, please report this.'})

async def register_page(request):
    return templates.TemplateResponse(request, 'register.html')

async def login(request):
    try:
        params = await request.form()
        username = params.get("username")
        password = params.get("password")

        # Get user
        SQL.execute("SELECT password, id FROM eventpanel_users WHERE username = %s", [username])
        data = SQL.fetchone()
        if data:
            # User exists
            try: 
                # Verify password
                ph.verify(data[0], password)
            except:
                # Verification failed
                raise Exception("incorrect password")

            # We know at this point that the password is good

            user_id = data[1]

            if ph.check_needs_rehash(data[0]):
                # Rehash the password if we need to (argon2 docs say to do this)
                new_hash = ph.hash(password)
                SQL.execute("UPDATE eventpanel_users SET password = %s WHERE id = %s;", [new_hash, user_id])
                print("login: updated hash")
            
            # Reponse code 303 because we want the browser to send a GET, not POST
            response = RedirectResponse("/", status_code=303)

            # Generate a token to authenticate the user (token expires after 18000 seconds)
            token = await create_token(user_id, 18000) 
            response.set_cookie("token", token, expires=18000, samesite="strict", secure=not debug)

            # Send it all to the browser
            return response
        else:
            raise Exception("user not found")
    except Exception as e:
        print(f"login failed: {e}")
        # Send them the login template again, but with a warning that the password is wrong.
        return templates.TemplateResponse(request, 'login.html', {'warn': 'Login failed (wrong password?)'})


# Some test code used to generate shifts
#async def the(request):
#    SQL.execute("SELECT start_time, end_time FROM eventpanel_shifts ORDER BY id DESC")
#    e = SQL.fetchone()
#    start = int(e[0]) + 7200
#    end = int(e[1]) + 7200
#    SQL.execute("INSERT INTO eventpanel_shifts (id, start_time, end_time) VALUES (NULL, %s, %s)", [start, end])
#    print(e)

async def login_page(request):
    return templates.TemplateResponse(request, 'login.html')

async def ban_user(request):
    try:
        user_id = await get_session(request)

        if not user_id: 
            return RedirectResponse("/login", status_code=303)

        if not await check_admin(user_id):
            return PlainTextResponse("you are not an admin, GTFO")

        roblox_id = request.query_params.get("roblox_id")

        SQL.execute("SELECT ip FROM eventpanel_users WHERE linked_roblox_id = %s", [roblox_id])
        ip_addr = SQL.fetchone()
        if not ip_addr:
            return PlainTextResponse("there is no user with that userid")
        
        ip_addr = ip_addr[0]

        if ip_addr == "none":
            SQL.execute("UPDATE eventpanel_users SET shadowban = 1 WHERE linked_roblox_id = %s", [roblox_id])
        else:
            SQL.execute("UPDATE eventpanel_users SET shadowban = 1 WHERE ip = %s", [ip_addr])

        if ip_addr != "none":
            SQL.execute("INSERT INTO eventpanel_banned_ips (id, ip) VALUES (NULL, %s)", [ip_addr])

        return PlainTextResponse(":crab: that user is now gone :crab:")
    except Exception as e:
        print(e)
        return PlainTextResponse("an error occurred")


app = Starlette(debug=debug, routes=[
    Route('/', homepage),
    Route('/panel', panel),
    Route('/get_shift_users', get_shift_users, methods=['GET']),
    Route('/shift_signup', shift_signup, methods=['GET']),
    Route('/ban_user', ban_user, methods=['GET']),
    Route('/login', login_page, methods=['GET']),
    Route('/login', login, methods=['POST']),
    Route('/register', register_page, methods=['GET']),
    Route('/register', register, methods=['POST']),
    Route('/link_roblox_account', link_roblox_account, methods=['GET']),
    Route('/check_shifts', check_shifts, methods=['GET']),
    Route('/check_allowed', check_allowed, methods=['GET']),
    Mount('/static', StaticFiles(directory='static'), name='static'),
])
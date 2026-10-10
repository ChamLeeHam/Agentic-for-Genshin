import json
import unittest
from unittest.mock import Mock

from genshin_assistant.integrations.miyoushe import Authorization, MiyousheClient, SignError,request


class CommunitySignTests(unittest.TestCase):
    def client(self, body, status=200, headers=None):
        session=Mock()
        session.request.return_value=Mock(status_code=status, headers=headers or {})
        session.request.return_value.json.return_value=body
        return MiyousheClient(Authorization('12345','fixture-cookie','fixture-stoken'),session),session

    def test_captcha_has_specific_code_and_never_retries_sign(self):
        client,session=self.client({'retcode':1034,'data':{'challenge':'private-proof'},'message':'private-response'})
        with self.assertRaises(SignError) as caught:client.community_sign()
        error=caught.exception
        self.assertEqual((error.code,error.stage,error.verification_reason),(1034,'原神社区签到','api_code'))
        self.assertIn('人工验证码',str(error))
        self.assertNotIn('private',str(error))
        session.request.assert_called_once()
        call=session.request.call_args
        self.assertEqual(json.loads(call.kwargs['data']),{'gids':'2'})
        self.assertFalse(call.kwargs['allow_redirects'])

    def test_risk_flags_and_http_auth_are_distinguished(self):
        cases=[({'retcode':0,'data':{'challenge':'private-proof'}},200,{},0,'challenge'),
               ({'retcode':0,'data':{'success':1}},200,{},0,'success'),
               ({'retcode':0,'data':{}},403,{},403,'http_auth'),
               ({'retcode':0,'data':{}},200,{'x-rpc-aigis':'private-proof'},0,'account_verification')]
        for body,status,headers,code,reason in cases:
            with self.subTest(reason=reason):
                client,session=self.client(body,status,headers)
                with self.assertRaises(SignError) as caught:client.community_sign()
                self.assertEqual((caught.exception.code,caught.exception.verification_reason),(code,reason))
                self.assertEqual(caught.exception.stage,'原神社区签到')
                self.assertNotIn('private-proof',str(caught.exception))
                session.request.assert_called_once()

    def test_success_and_already_signed_remain_successful(self):
        for body,status in [({'retcode':0,'data':{'points':30}},'签到成功'),({'retcode':-5003,'data':None},'今日已签到'),({'retcode':1008,'data':None},'今日已签到')]:
            client,session=self.client(body)
            self.assertEqual(client.community_sign()['status'],status)
            session.request.assert_called_once()
    def test_1008_is_not_success_for_an_unrelated_endpoint(self):
        client,session=self.client({'retcode':1008,'data':None})
        with self.assertRaises(SignError):request(session,'GET','https://api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie')
        client,session=self.client({'retcode':1008,'data':None},headers={'x-rpc-aigis':'private-proof'})
        with self.assertRaises(SignError) as caught:client.community_sign()
        self.assertEqual(caught.exception.status,'需验证')

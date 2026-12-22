import {test,expect} from '@playwright/test'
import {randomUUID} from 'node:crypto'

test('register, edit profile, chat, approve, track and restore history',async({page})=>{
 const email='phase5-'+randomUUID()+'@example.org',password=randomUUID()
 await page.goto('/')
 await page.getByText('New to Twiggy? Create an account').click()
 await page.getByLabel('Email address').fill(email);await page.getByLabel('Password').fill(password)
 await page.getByRole('button',{name:'Create account',exact:true}).click()
 await page.getByRole('button',{name:'Profile',exact:true}).click()
 await page.getByLabel('Default budget (INR)').fill('3500')
 await page.getByRole('button',{name:'Save profile'}).click()
 await expect(page.getByText('Profile saved.')).toBeVisible()
 await page.getByRole('button',{name:'Chat',exact:true}).click()
 async function say(text:string){await page.getByLabel('Message Genie').fill(text);await page.getByLabel('Send message').click()}

 const confirm=page.getByRole('button',{name:'Confirm order',exact:true})
 async function requestPreview(text:string){
   for(let attempt=0;attempt<3;attempt++){
     await say(text)
     await page.getByLabel('Stop stream').waitFor({state:'hidden',timeout:90000})
     const response=page.locator('article').last()
     await expect(response.locator('.reply')).toBeVisible()
     if (!(await response.getByRole('alert').count())) {await expect(confirm).toBeVisible();return}
     // Only retry a known provider failure before the first tool invocation.
     await expect(response.getByRole('alert')).toHaveText('agent unavailable')
     await expect(response.locator('details')).toHaveCount(0)
     await page.getByRole('button',{name:'Chat',exact:true}).click()
   }
   throw Error('Provider unavailable before tool execution')
 }
 await requestPreview('Order one Mysore Masala Dosa from Chaat Hub 1 in Bengaluru.')
 await requestPreview('Make it two')
 await expect(page.locator('.cart')).toContainText('2 ×')
 await confirm.click()
 await expect(page.locator('.reply').last()).toContainText('PLACED')
 await page.getByRole('button',{name:'Orders',exact:true}).click()
 await page.locator('.orderrow').first().click()
 await expect(page.locator('.tracking')).toContainText('Mysore Masala Dosa')
 await page.getByRole('button',{name:'Cancel simulated order'}).click()
 await expect(page.locator('.tracking')).toContainText('cancelled')
 await page.getByRole('button',{name:'Chat',exact:true}).click()
 await page.getByRole('button',{name:'New conversation'}).click()
 await requestPreview('Order 7 Mysore Masala Dosa from Chaat Hub 1 in Bengaluru.')
 await expect(confirm).toBeVisible()
 await confirm.click()
 await page.getByRole('button',{name:'Approve additional amount'}).click()
 await expect(page.locator('.reply').last()).toContainText('PLACED')
 await page.reload()
 await expect(page.locator('.reply').last()).toContainText('PLACED')
 await page.locator('details').last().locator('summary').click()
 await expect(page.locator('details').last()).toContainText('place order')
 await page.setViewportSize({width:390,height:844})
 await page.getByLabel('Conversations',{exact:true}).click()
 await expect(page.getByRole('button',{name:'New conversation'})).toBeVisible()
 await page.getByLabel('Close sidebar').click()
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
 await page.getByLabel('Sign out').click()
 await page.getByLabel('Email address').fill(email);await page.getByLabel('Password').fill(password)
 await page.getByRole('button',{name:'Sign in',exact:true}).click()
 await expect(page.getByRole('heading',{name:'Genie kitchen.'})).toBeVisible()
})


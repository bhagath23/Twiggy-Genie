import {defineConfig} from '@playwright/test'
export default defineConfig({testDir:'tests',workers:1,timeout:240000,expect:{timeout:70000},use:{baseURL:'http://127.0.0.1:5185',channel:'chrome',trace:'off',video:'off'}})
